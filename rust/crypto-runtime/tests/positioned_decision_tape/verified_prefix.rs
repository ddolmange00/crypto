use super::*;

#[test]
fn prefix_requires_successful_full_range_eof_not_just_terminal_iteration() -> Fallible<()> {
    let rows = store_rows(encode_step(&build_step(MINUTE, 10)?)?);
    let end = u64::try_from(rows.len())?;
    let mut reader =
        PositionedTapeReader::new(rows.clone().into_iter().map(Ok), Some((1, end)), false)?;
    assert!(reader.verified_prefix().is_none());
    let cut = reader.next().ok_or("cut")??;
    assert!(
        reader.verified_prefix().is_none(),
        "last cut does not prove physical EOF"
    );
    assert!(reader.next().is_none());
    let prefix = reader.verified_prefix().ok_or("verified EOF")?;
    assert_eq!(prefix.first_seq, 1);
    assert_eq!(prefix.digest, cut.position.prefix_digest);
    assert!(reader.next().is_none());
    assert_eq!(reader.verified_prefix(), Some(prefix));

    let mut incomplete =
        PositionedTapeReader::new(rows.clone().into_iter().map(Ok), Some((1, end + 1)), false)?;
    assert!(incomplete.next().ok_or("complete cut")?.is_ok());
    assert!(incomplete.next().ok_or("missing range error")?.is_err());
    assert!(incomplete.next().is_none());
    assert!(incomplete.verified_prefix().is_none());

    let mut malformed = rows;
    malformed[0].tape_seq = 2;
    let mut failed =
        PositionedTapeReader::new(malformed.into_iter().map(Ok), Some((1, end)), false)?;
    assert!(failed.next().ok_or("range error")?.is_err());
    assert!(failed.next().is_none());
    assert!(failed.verified_prefix().is_none());
    Ok(())
}
