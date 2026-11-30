use nucleo_matcher::{
    pattern::{CaseMatching, Normalization, Pattern},
    Config, Matcher, Utf32String,
};
use serde::Deserialize;
use serde_json::{json, Value};
use std::{
    collections::HashSet,
    io::{self, BufRead, Write},
    sync::{
        atomic::{AtomicU64, Ordering},
        mpsc, Arc,
    },
    thread,
};
use unicode_segmentation::UnicodeSegmentation;

const HELP: &str = r#"nucleo-helper-util [--help | --version]

Persistent Nucleo matching. Reads one JSON (JavaScript Object Notation) object
per line on standard input and writes one response per line on standard output.
It does not open files, draw an interface, or execute editor commands.

Requests:
  {"op":"replace","items":[{"id":"a","text":"src/main.rs"}]}
  {"op":"append","items":[{"id":"b","text":"src/lib.rs"}]}
  {"op":"query","id":1,"query":"main","limit":1000,"paths":true}

Item identifiers are unique strings. replace and append validate the whole
batch before modifying the list. Each successful update increments revision.
Query identifiers can be any JSON value. limit defaults to 1000; paths to false.
Matching uses smart case, normalization, and Nucleo's extended pattern syntax.
Equal scores retain insertion order. An empty query matches all items.

Responses:
  {"type":"updated","revision":1,"count":1}
  {"type":"matches","id":1,"revision":1,"total":1,"items":[
    {"id":"a","score":100,"ranges":[[4,5],[5,6],[6,7],[7,8]]}]}
  {"type":"error","message":"..."}

ranges are zero-based UTF-8 (Unicode Transformation Format, 8-bit) byte ranges,
with exclusive ends, in the original item text. Matching a grapheme highlights
the entire grapheme. total counts all matches, before the limit is applied.
Queries supersede older pending queries. Item updates rerun the latest query.
Consumers must check both the query identifier and revision before displaying
results. Input is read concurrently, so obsolete matching can be interrupted.
Closing standard input finishes the latest pending work and exits.
"#;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct InputItem {
    id: String,
    text: String,
}
struct Item {
    id: String,
    text: String,
    haystack: Utf32String,
}
#[derive(Clone, Deserialize)]
#[serde(deny_unknown_fields)]
struct Query {
    id: Value,
    query: String,
    #[serde(default = "default_limit")]
    limit: usize,
    #[serde(default)]
    paths: bool,
}
fn default_limit() -> usize {
    1000
}
#[derive(Deserialize)]
#[serde(tag = "op", rename_all = "lowercase", deny_unknown_fields)]
enum Request {
    Replace { items: Vec<InputItem> },
    Append { items: Vec<InputItem> },
    Query(Query),
}

fn emit(output: &mut impl Write, response: Value) -> io::Result<()> {
    serde_json::to_writer(&mut *output, &response)?;
    output.write_all(b"\n")?;
    output.flush()
}

fn update(items: &mut Vec<Item>, batch: Vec<InputItem>, replace: bool) -> Result<(), String> {
    let mut ids: HashSet<&str> = if replace {
        HashSet::new()
    } else {
        items.iter().map(|i| i.id.as_str()).collect()
    };
    for item in &batch {
        if !ids.insert(&item.id) {
            return Err(format!("Duplicate item identifier: {}", item.id));
        }
    }
    if replace {
        items.clear();
    }
    items.extend(batch.into_iter().map(|item| Item {
        haystack: Utf32String::from(item.text.as_str()),
        id: item.id,
        text: item.text,
    }));
    Ok(())
}

fn matches(
    items: &[Item],
    query: &Query,
    epoch: u64,
    latest: &AtomicU64,
    revision: u64,
) -> Option<Value> {
    let config = if query.paths {
        Config::DEFAULT.match_paths()
    } else {
        Config::DEFAULT
    };
    let mut matcher = Matcher::new(config);
    let pattern = Pattern::parse(&query.query, CaseMatching::Smart, Normalization::Smart);
    let mut ranked = Vec::new();
    for (index, item) in items.iter().enumerate() {
        if index % 256 == 0 && latest.load(Ordering::Relaxed) != epoch {
            return None;
        }
        if let Some(score) = pattern.score(item.haystack.slice(..), &mut matcher) {
            ranked.push((index, score));
        }
    }
    ranked.sort_unstable_by_key(|&(index, score)| (std::cmp::Reverse(score), index));
    let total = ranked.len();
    let mut results = Vec::new();
    for &(index, score) in ranked.iter().take(query.limit) {
        if latest.load(Ordering::Relaxed) != epoch {
            return None;
        }
        let item = &items[index];
        let mut indices = Vec::new();
        pattern.indices(item.haystack.slice(..), &mut matcher, &mut indices);
        indices.sort_unstable();
        indices.dedup();
        let graphemes: Vec<_> = item.text.grapheme_indices(true).collect();
        let ranges: Vec<_> = indices
            .into_iter()
            .map(|i| {
                let (start, text) = graphemes[i as usize];
                [start, start + text.len()]
            })
            .collect();
        results.push(json!({"id": item.id, "score": score, "ranges": ranges}));
    }
    Some(
        json!({"type":"matches", "id":query.id, "revision":revision, "total":total, "items":results}),
    )
}

fn serve(input: impl BufRead + Send + 'static, mut output: impl Write) -> io::Result<()> {
    let latest = Arc::new(AtomicU64::new(0));
    let reader_epoch = latest.clone();
    let (sender, receiver) = mpsc::sync_channel(64);
    thread::spawn(move || {
        for line in input.lines() {
            let request = line
                .map_err(|e| e.to_string())
                .and_then(|line| serde_json::from_str::<Request>(&line).map_err(|e| e.to_string()));
            let epoch = reader_epoch.fetch_add(1, Ordering::Relaxed) + 1;
            if sender.send((epoch, request)).is_err() {
                break;
            }
        }
    });
    let mut items = Vec::new();
    let mut query = None;
    let mut revision = 0;
    while let Ok(first) = receiver.recv() {
        let mut pending = Some(first);
        let mut epoch = 0;
        while let Some((current, request)) = pending {
            epoch = current;
            let result = match request {
                Ok(Request::Query(value)) => {
                    query = Some(value);
                    Ok(false)
                }
                Ok(Request::Replace { items: batch }) => {
                    update(&mut items, batch, true).map(|_| true)
                }
                Ok(Request::Append { items: batch }) => {
                    update(&mut items, batch, false).map(|_| true)
                }
                Err(error) => Err(error),
            };
            match result {
                Ok(true) => {
                    revision += 1;
                    emit(
                        &mut output,
                        json!({"type":"updated", "revision":revision, "count":items.len()}),
                    )?;
                }
                Ok(false) => {}
                Err(message) => emit(&mut output, json!({"type":"error", "message":message}))?,
            }
            pending = receiver.try_recv().ok();
        }
        if let Some(query) = &query {
            if let Some(response) = matches(&items, query, epoch, &latest, revision) {
                emit(&mut output, response)?;
            }
        }
    }
    Ok(())
}

fn main() -> io::Result<()> {
    match std::env::args().nth(1).as_deref() {
        Some("--help" | "-h") => println!("{HELP}"),
        Some("--version" | "-V") => println!("nucleo-helper-util {}", env!("CARGO_PKG_VERSION")),
        None => serve(io::BufReader::new(io::stdin()), io::stdout().lock())?,
        Some(arg) => {
            eprintln!("Unknown argument: {arg}");
            std::process::exit(2);
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    fn item(id: &str, text: &str) -> InputItem {
        InputItem {
            id: id.into(),
            text: text.into(),
        }
    }
    #[test]
    fn ranking_unicode_and_limits() {
        let mut items = Vec::new();
        update(
            &mut items,
            vec![
                item("a", "xxmain.rs"),
                item("b", "main.rs"),
                item("c", "cafe\u{301}.rs"),
            ],
            true,
        )
        .unwrap();
        let query = Query {
            id: json!(7),
            query: "main".into(),
            limit: 1,
            paths: true,
        };
        let result = matches(&items, &query, 0, &AtomicU64::new(0), 3).unwrap();
        assert_eq!(result["items"][0]["id"], "b");
        assert_eq!(result["total"], 2);
        assert_eq!(result["revision"], 3);
        let query = Query {
            query: "cafe".into(),
            ..query
        };
        let result = matches(&items, &query, 0, &AtomicU64::new(0), 3).unwrap();
        assert_eq!(result["items"][0]["ranges"][3], json!([3, 6]));
    }
    #[test]
    fn updates_are_atomic_and_queries_cancellable() {
        let mut items = Vec::new();
        update(&mut items, vec![item("a", "abc")], true).unwrap();
        assert!(update(&mut items, vec![item("b", "b"), item("a", "a")], false).is_err());
        assert_eq!(items.len(), 1);
        let q = Query {
            id: json!(1),
            query: "".into(),
            limit: 10,
            paths: false,
        };
        assert!(matches(&items, &q, 0, &AtomicU64::new(1), 0).is_none());
    }
    #[test]
    fn protocol_survives_errors_and_finishes_latest_query() {
        let input = b"{\"op\":\"replace\",\"items\":[{\"id\":\"a\",\"text\":\"abc\"}]}\nnot-json\n{\"op\":\"query\",\"id\":9,\"query\":\"abc\"}\n";
        let mut output = Vec::new();
        serve(io::Cursor::new(input), &mut output).unwrap();
        let lines: Vec<Value> = String::from_utf8(output)
            .unwrap()
            .lines()
            .map(|s| serde_json::from_str(s).unwrap())
            .collect();
        assert!(lines.iter().any(|v| v["type"] == "error"));
        assert_eq!(lines.last().unwrap()["id"], 9);
        assert_eq!(lines.last().unwrap()["items"][0]["id"], "a");
    }
}
