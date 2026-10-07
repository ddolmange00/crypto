use std::collections::BTreeMap;
use std::error::Error;
use std::fs;

use crypto_domain::canonical::tagged_hash;
use crypto_domain::ids::Digest32;
use crypto_store::checkpoint::{
    CheckpointEncodingObservation, CheckpointError, CheckpointLimits, SNAPSHOT_TAG,
    read_checkpoint, read_checkpoint_with_seed, write_checkpoint, write_checkpoint_observed,
};
use crypto_store::ledger::CheckpointFile;
use serde::{Deserialize, Serialize};
use tempfile::TempDir;

type TestResult = Result<(), Box<dyn Error>>;

struct CallerRows(usize);
impl<'de> serde::de::DeserializeSeed<'de> for CallerRows {
    type Value = Vec<u64>;
    fn deserialize<D: serde::Deserializer<'de>>(self, d: D) -> Result<Self::Value, D::Error> {
        impl<'de> serde::de::Visitor<'de> for CallerRows {
            type Value = Vec<u64>;
            fn expecting(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
                f.write_str("explicit caller-bounded rows")
            }
            fn visit_seq<A: serde::de::SeqAccess<'de>>(
                self,
                mut seq: A,
            ) -> Result<Self::Value, A::Error> {
                struct Row(bool);
                impl<'de> serde::de::DeserializeSeed<'de> for Row {
                    type Value = u64;
                    fn deserialize<D: serde::Deserializer<'de>>(
                        self,
                        d: D,
                    ) -> Result<u64, D::Error> {
                        if !self.0 {
                            return Err(serde::de::Error::custom("caller row budget"));
                        }
                        u64::deserialize(d)
                    }
                }
                let mut rows = Vec::new();
                while let Some(row) = seq.next_element_seed(Row(rows.len() < self.0))? {
                    rows.push(row);
                }
                Ok(rows)
            }
        }
        d.deserialize_seq(self)
    }
}

fn limits() -> CheckpointLimits {
    CheckpointLimits {
        max_file_bytes: 8 * 1024 * 1024,
        max_frame_bytes: 1024 * 1024,
        max_frame_uncompressed_bytes: 1024 * 1024,
        max_tokens: 100_000,
        max_text_bytes: 1024 * 1024,
        max_scalar_bytes: 128,
        max_depth: 64,
        frame_rows: 8,
        frame_text_bytes: 128,
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
enum External {
    Unit,
    Newtype(u128),
    Tuple(i128, String),
    Struct { enabled: bool },
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(tag = "type", content = "value")]
enum Adjacent {
    Unit,
    Data(Vec<u64>),
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(tag = "kind")]
enum Internal {
    Unit,
    Data { value: i64, label: String },
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
struct Common {
    id: u64,
    text: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
struct Flattened {
    #[serde(flatten)]
    common: Common,
    #[serde(flatten)]
    extra: BTreeMap<String, i32>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
struct Fixture {
    wide_signed: Vec<i128>,
    rows: Vec<Common>,
    extremes: (u8, u16, u32, u64, u128, i8, i16, i32, i64, i128),
    nested: Vec<BTreeMap<i64, Vec<Option<String>>>>,
    options: Vec<Option<()>>,
    f32s: Vec<f32>,
    f64s: Vec<f64>,
    external: Vec<External>,
    adjacent: Vec<Adjacent>,
    internal: Vec<Internal>,
    flattened: Flattened,
}

fn fixture() -> Fixture {
    Fixture {
        wide_signed: vec![i128::MIN, -1, 0, 1, i128::MAX],
        rows: (0..33)
            .map(|id| Common {
                id,
                text: format!("row {id}: 한글 λ\n\u{0000}"),
            })
            .collect(),
        extremes: (
            u8::MAX,
            u16::MAX,
            u32::MAX,
            u64::MAX,
            u128::MAX,
            i8::MIN,
            i16::MIN,
            i32::MIN,
            i64::MIN,
            i128::MIN,
        ),
        nested: vec![BTreeMap::from([(
            i64::MIN,
            vec![None, Some(String::new()), Some("nested".into())],
        )])],
        options: vec![None, Some(()), None],
        f32s: vec![
            0.0,
            -0.0,
            f32::MIN,
            f32::MAX,
            f32::INFINITY,
            f32::from_bits(0x7fc0_1234),
        ],
        f64s: vec![
            0.0,
            -0.0,
            f64::MIN,
            f64::MAX,
            f64::NEG_INFINITY,
            f64::from_bits(0x7ff8_0000_0000_1234),
        ],
        external: vec![
            External::Unit,
            External::Newtype(u128::MAX),
            External::Tuple(i128::MIN, "tuple".into()),
            External::Struct { enabled: true },
        ],
        adjacent: vec![Adjacent::Unit, Adjacent::Data(vec![0, u64::MAX])],
        internal: vec![
            Internal::Unit,
            Internal::Data {
                value: i64::MIN,
                label: "internal".into(),
            },
        ],
        flattened: Flattened {
            common: Common {
                id: u64::MAX,
                text: "flatten".into(),
            },
            extra: BTreeMap::from([("other".into(), -3)]),
        },
    }
}

fn assert_exact(actual: Fixture, expected: &Fixture) {
    assert_eq!(actual.wide_signed, expected.wide_signed);
    assert_eq!(actual.rows, expected.rows);
    assert_eq!(actual.extremes, expected.extremes);
    assert_eq!(actual.nested, expected.nested);
    assert_eq!(actual.options, expected.options);
    assert_eq!(
        actual
            .f32s
            .iter()
            .map(|value| value.to_bits())
            .collect::<Vec<_>>(),
        expected
            .f32s
            .iter()
            .map(|value| value.to_bits())
            .collect::<Vec<_>>()
    );
    assert_eq!(
        actual
            .f64s
            .iter()
            .map(|value| value.to_bits())
            .collect::<Vec<_>>(),
        expected
            .f64s
            .iter()
            .map(|value| value.to_bits())
            .collect::<Vec<_>>()
    );
    assert_eq!(actual.external, expected.external);
    assert_eq!(actual.adjacent, expected.adjacent);
    assert_eq!(actual.internal, expected.internal);
    assert_eq!(actual.flattened, expected.flattened);
}

#[test]
fn typed_multiframe_roundtrip_is_bit_exact_and_content_address_is_reused() -> TestResult {
    let root = TempDir::new()?;
    let state = fixture();
    let first = write_checkpoint(root.path(), "snapshots", &state, limits())?;
    let second = write_checkpoint(root.path(), "snapshots", &state, limits())?;
    assert_eq!(first, second);
    assert_eq!(fs::read_dir(root.path().join("snapshots"))?.count(), 1);
    let artifact = fs::read(root.path().join(&first.path))?;
    assert_eq!(&artifact[..8], b"CV3CP001");
    let mut cursor = 8usize;
    let mut frames = 0;
    loop {
        let header: [u8; 8] = artifact
            .get(cursor..cursor + 8)
            .ok_or("frame header")?
            .try_into()?;
        let length = usize::try_from(u64::from_le_bytes(header))?;
        cursor += 8;
        if length == 0 {
            break;
        }
        cursor = cursor.checked_add(length).ok_or("frame overflow")?;
        assert!(cursor <= artifact.len());
        frames += 1;
    }
    assert!(
        frames > 1,
        "fixture must force actual multiple compressed frames"
    );
    assert_eq!(cursor, artifact.len());
    assert_exact(read_checkpoint(root.path(), &first, limits())?, &state);
    let decoded: Vec<Option<()>> = read_checkpoint(
        root.path(),
        &write_checkpoint(root.path(), "unit", &vec![Some(()), None], limits())?,
        limits(),
    )?;
    assert_eq!(decoded, vec![Some(()), None]);
    let rows: Vec<u64> = (0..33).collect();
    let pointer = write_checkpoint(root.path(), "seed", &rows, limits())?;
    let before = fs::read(root.path().join(&pointer.path))?;
    assert_eq!(
        read_checkpoint_with_seed(root.path(), &pointer, limits(), CallerRows(33))?,
        rows
    );
    let error = read_checkpoint_with_seed(root.path(), &pointer, limits(), CallerRows(32))
        .err()
        .ok_or("caller row budget must refuse")?;
    assert!(error.to_string().contains("caller row budget"));
    let mut small = limits();
    small.max_tokens = 2;
    assert!(read_checkpoint_with_seed(root.path(), &pointer, small, CallerRows(33)).is_err());
    assert_eq!(fs::read(root.path().join(&pointer.path))?, before);
    Ok(())
}

fn forged(
    root: &std::path::Path,
    original: &CheckpointFile,
    bytes: &[u8],
) -> Result<CheckpointFile, Box<dyn Error>> {
    let digest = Digest32(tagged_hash(SNAPSHOT_TAG, bytes));
    let original_path = std::path::Path::new(&original.path);
    let extension = original_path
        .extension()
        .and_then(|extension| extension.to_str())
        .ok_or("artifact extension")?;
    let relative = original_path.with_file_name(format!("{}.{}", digest.to_hex(), extension));
    fs::write(root.join(&relative), bytes)?;
    Ok(CheckpointFile {
        sha256: digest,
        path: relative.to_str().ok_or("relative path")?.replace('\\', "/"),
        bytes: bytes.len() as u64,
    })
}

#[test]
fn refuses_altered_truncated_trailing_and_mismatched_pointer() -> TestResult {
    let root = TempDir::new()?;
    let pointer = write_checkpoint(root.path(), "snapshots", &fixture(), limits())?;
    let original = fs::read(root.path().join(&pointer.path))?;
    let mut wrong_size = pointer.clone();
    wrong_size.bytes += 1;
    assert!(read_checkpoint::<Fixture>(root.path(), &wrong_size, limits()).is_err());
    let mut wrong_hash = pointer.clone();
    wrong_hash.sha256 = Digest32([255; 32]);
    assert!(read_checkpoint::<Fixture>(root.path(), &wrong_hash, limits()).is_err());
    let mut altered = original.clone();
    let middle = altered.len() / 2;
    altered[middle] ^= 1;
    fs::write(root.path().join(&pointer.path), &altered)?;
    assert!(read_checkpoint::<Fixture>(root.path(), &pointer, limits()).is_err());
    fs::write(root.path().join(&pointer.path), &original)?;
    let truncated = forged(root.path(), &pointer, &original[..original.len() - 1])?;
    assert!(read_checkpoint::<Fixture>(root.path(), &truncated, limits()).is_err());
    let mut trailing = original;
    trailing.extend_from_slice(b"unexpected trailing bytes");
    let trailing = forged(root.path(), &pointer, &trailing)?;
    assert!(read_checkpoint::<Fixture>(root.path(), &trailing, limits()).is_err());
    Ok(())
}

#[test]
fn refuses_traversal_and_absolute_paths_without_writing_outside_root() -> TestResult {
    // Even a failing path guard may touch only this test's owned temporary parent.
    let scratch = TempDir::new()?;
    let root = scratch.path().join("root");
    let outside = scratch.path().join("outside");
    fs::create_dir(&root)?;
    fs::create_dir(&outside)?;
    let absolute = outside.join("artifact");
    for directory in [
        "../escape",
        "snapshots/../../escape",
        absolute.to_str().ok_or("absolute path")?,
    ] {
        assert!(
            write_checkpoint(&root, directory, &vec![1u64], limits()).is_err(),
            "accepted {directory}"
        );
    }
    assert_eq!(fs::read_dir(&outside)?.count(), 0);
    assert!(!scratch.path().join("escape").exists());
    let valid = write_checkpoint(&root, "snapshots", &vec![1u64], limits())?;
    for path in [
        "../escape".to_owned(),
        absolute.to_str().ok_or("absolute path")?.to_owned(),
    ] {
        let mut pointer = valid.clone();
        pointer.path = path;
        assert!(read_checkpoint::<Vec<u64>>(&root, &pointer, limits()).is_err());
    }
    Ok(())
}

fn assert_limit<T>(result: Result<T, CheckpointError>, expected: &str) -> TestResult {
    let error = result.err().ok_or("expected checkpoint limit refusal")?;
    assert!(
        matches!(&error,CheckpointError::Limit(label) if *label==expected),
        "expected {expected}, got {error}"
    );
    Ok(())
}

#[test]
fn read_refuses_each_real_resource_boundary_after_authentication() -> TestResult {
    let root = TempDir::new()?;
    let pointer = write_checkpoint(root.path(), "snapshots", &fixture(), limits())?;
    for boundary in [
        "file bytes",
        "frame bytes",
        "frame uncompressed bytes",
        "tokens",
        "text bytes",
        "scalar bytes",
        "nesting depth",
    ] {
        let mut budget = limits();
        match boundary {
            "file bytes" => {
                budget.max_file_bytes = pointer.bytes - 1;
                budget.max_frame_bytes = budget.max_file_bytes.min(budget.max_frame_bytes);
            }
            "frame bytes" => budget.max_frame_bytes = 1,
            "frame uncompressed bytes" => {
                budget.max_frame_uncompressed_bytes = 64;
                budget.frame_text_bytes = 64;
                budget.max_scalar_bytes = 64;
            }
            "tokens" => budget.max_tokens = 256,
            "text bytes" => budget.max_text_bytes = 1,
            "scalar bytes" => budget.max_scalar_bytes = 1,
            _ => budget.max_depth = 1,
        }
        budget.validate()?;
        assert_limit(
            read_checkpoint::<Fixture>(root.path(), &pointer, budget),
            boundary,
        )?;
    }
    Ok(())
}

#[test]
fn serializer_refuses_depth_and_container_budget_before_publication() -> TestResult {
    let root = TempDir::new()?;
    let mut budget = limits();
    budget.max_depth = 1;
    assert_limit(
        write_checkpoint(root.path(), "deep", &vec![vec![1u64]], budget),
        "nesting depth",
    )?;
    let mut budget = limits();
    budget.max_tokens = 8;
    assert_limit(
        write_checkpoint(root.path(), "container", &vec![0u64; 9], budget),
        "container length",
    )?;
    Ok(())
}

#[test]
fn optional_encoding_observation_preserves_wire_and_failed_resource_fences() -> TestResult {
    let root = TempDir::new()?;
    let state = fixture();
    let original = write_checkpoint(root.path(), "wire", &state, limits())?;
    let mut observed = CheckpointEncodingObservation::default();
    struct SinglePass<'a> {
        value: &'a Fixture,
        calls: std::cell::Cell<u8>,
    }
    impl Serialize for SinglePass<'_> {
        fn serialize<S: serde::Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
            if self.calls.replace(1) != 0 {
                return Err(serde::ser::Error::custom("native source traversed twice"));
            }
            self.value.serialize(serializer)
        }
    }
    let source = SinglePass {
        value: &state,
        calls: std::cell::Cell::new(0),
    };
    let pointer = write_checkpoint_observed(root.path(), "wire", &source, limits(), &mut observed)?;
    assert_eq!(
        pointer, original,
        "metadata cannot change immutable bytes or identity"
    );
    assert_exact(read_checkpoint(root.path(), &pointer, limits())?, &state);
    assert!(observed.serialization_completed && observed.artifact_published);
    assert!(observed.failure.is_none());
    assert_eq!(observed.accepted, observed.attempted);
    assert!(observed.accepted.field_key_bytes > 0);
    assert!(observed.accepted.enum_tag_bytes > 0);
    assert!(observed.accepted.value_text_bytes > 0);
    assert!(observed.accepted.integer128_bytes > 0);
    let metadata = serde_json::to_string(&observed)?;
    assert!(!metadata.contains("한글") && !metadata.contains("\"other\""));
    let full_usage = observed.accepted;
    for boundary in ["text bytes", "tokens"] {
        let mut budget = limits();
        match boundary {
            "text bytes" => budget.max_text_bytes = full_usage.variable_bytes - 1,
            _ => budget.max_tokens = full_usage.tokens - 1,
        }
        assert_limit(
            write_checkpoint(root.path(), "refused", &state, budget),
            boundary,
        )?;
        assert_limit(
            write_checkpoint_observed(root.path(), "refused", &state, budget, &mut observed),
            boundary,
        )?;
        assert!(!observed.serialization_completed && !observed.artifact_published);
        let failure = observed
            .failure
            .as_ref()
            .ok_or("missing failed prefix observation")?;
        assert_eq!(failure.limit, Some(boundary));
        assert_eq!(failure.stage, "TOKEN_BUFFER");
        assert_eq!(observed.attempted.tokens, observed.accepted.tokens + 1);
        assert!(observed.accepted.variable_bytes <= budget.max_text_bytes);
        assert!(observed.accepted.tokens <= budget.max_tokens);
        assert_eq!(fs::read_dir(root.path().join("refused"))?.count(), 0);
        assert_limit(
            read_checkpoint::<Fixture>(root.path(), &original, budget),
            boundary,
        )?;
    }

    struct RawBytes<'a>(&'a [u8]);
    impl Serialize for RawBytes<'_> {
        fn serialize<S: serde::Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
            serializer.serialize_bytes(self.0)
        }
    }
    let bytes = RawBytes(b"not-retained-source-bytes");
    let original = write_checkpoint(root.path(), "binary", &bytes, limits())?;
    let pointer =
        write_checkpoint_observed(root.path(), "binary", &bytes, limits(), &mut observed)?;
    assert_eq!(pointer, original);
    assert_eq!(observed.accepted.binary_bytes, bytes.0.len() as u64);
    assert_eq!(observed.accepted.variable_bytes, bytes.0.len() as u64);
    assert!(!serde_json::to_string(&observed)?.contains("not-retained-source-bytes"));

    struct Aborted;
    impl Serialize for Aborted {
        fn serialize<S: serde::Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
            use serde::ser::SerializeStruct;
            let mut value = serializer.serialize_struct("Aborted", 2)?;
            value.serialize_field("accepted", &7u64)?;
            Err(serde::ser::Error::custom(
                "unrecorded private source message",
            ))
        }
    }
    let result =
        write_checkpoint_observed(root.path(), "aborted", &Aborted, limits(), &mut observed);
    assert!(matches!(result, Err(CheckpointError::Format(_))));
    assert!(observed.accepted.tokens > 0 && !observed.artifact_published);
    let failure = observed
        .failure
        .as_ref()
        .ok_or("serializer failure location")?;
    assert_eq!(failure.schema, Some("Aborted"));
    assert_eq!(failure.kind, "FORMAT");
    assert!(!serde_json::to_string(&observed)?.contains("unrecorded private source message"));
    Ok(())
}
