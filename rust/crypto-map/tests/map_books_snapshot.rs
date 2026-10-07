mod lsm_fixture;
use crypto_domain::level::{RelativePosition, ZoneView};
use crypto_domain::symbol::Symbol;
use crypto_domain::time::Tf;
use crypto_map::lsm::{LsmBook, RangeSource, StfClose};
use crypto_map::views::ViewSet;
use lsm_fixture::*;

#[test]
fn exact_view_set_rejects_foreign_members_missing_anchor_and_bad_statistics() -> TestResult {
    let at = hour(1);
    let mut views = view_set(at, vec![zone_entry(RelativePosition::Below)?])?;
    views.a_s = 100.123_456_789_123_45;
    let mut fields = views.views[0].view.into_fields();
    fields.a_s_f64 = views.a_s;
    views.views[0].view = ZoneView::try_from(fields)?;
    let source = views.capture_snapshot(at);
    let restored = ViewSet::restore_snapshot_checked(source.clone(), at, 100)?;
    assert_eq!(restored.capture_snapshot(at), source);
    assert_eq!(restored.a_s.to_bits(), views.a_s.to_bits());
    let mut s = source.clone();
    s.views[0].members[0].symbol = Symbol::ETH;
    assert!(ViewSet::restore_snapshot_checked(s, at, 100).is_err());
    let mut s = source.clone();
    s.views[0].anchor_member.anchor = px(1);
    assert!(ViewSet::restore_snapshot_checked(s, at, 100).is_err());
    let mut s = source.clone();
    s.a_bits = f64::NAN.to_bits();
    assert!(ViewSet::restore_snapshot_checked(s, at, 100).is_err());
    let mut s = source.clone();
    s.views[0].members[0].available_at = hour(2);
    assert!(ViewSet::restore_snapshot_checked(s, at, 100).is_err());
    assert!(ViewSet::restore_snapshot_checked(source, at, 1).is_err());
    Ok(())
}

#[test]
fn whole_lsm_book_retains_gapped_cursor_and_next_touch_without_duplicate_event() -> TestResult {
    let mut a = LsmBook::create(Symbol::BTC, Tf::H1)?;
    let first = h1(0, Ohlc(9900, 9900, 9900, 9900))?;
    let views = view_set(hour(1), vec![zone_entry(RelativePosition::Below)?])?;
    a.apply_stf_close(
        StfClose::Closed {
            bar: &first,
            range_source: RangeSource::Intrabar,
        },
        Some(&views),
        &ctx(hour(1)),
        &policy(),
    )?;
    let touch = m1(1, 0, Ohlc(9990, 10010, 9985, 9995))?;
    a.apply_intrabar_bar(&views, &touch, &ctx(touch.close_time()?), &policy())?;
    let gap = h1(1, Ohlc(9995, 9995, 9995, 9995))?.bar_ref()?;
    a.apply_stf_close(
        StfClose::Gapped { bar_ref: gap },
        None,
        &ctx(hour(2)),
        &policy(),
    )?;
    let source = a.capture_snapshot(hour(2));
    let mut b = LsmBook::restore_snapshot_checked(source.clone(), hour(2), 100)?;
    assert_eq!(a.last_close, Some(hour(1)));
    assert_eq!(b.last_gap, Some(hour(2)));
    let next = m1(2, 0, Ohlc(9990, 10010, 9985, 9995))?;
    let expected = a.apply_intrabar_bar(&views, &next, &ctx(next.close_time()?), &policy())?;
    let actual = b.apply_intrabar_bar(&views, &next, &ctx(next.close_time()?), &policy())?;
    assert_eq!(actual, expected);
    assert_eq!(
        a.capture_snapshot(next.close_time()?),
        b.capture_snapshot(next.close_time()?)
    );
    assert!(
        b.apply_intrabar_bar(&views, &next, &ctx(next.close_time()?), &policy())?
            .is_empty()
    );
    let mut bad = source.clone();
    bad.tracks.push(bad.tracks[0].clone());
    assert!(LsmBook::restore_snapshot_checked(bad, hour(2), 100).is_err());
    let mut bad = source;
    bad.last_close = Some(hour(2));
    assert!(LsmBook::restore_snapshot_checked(bad, hour(2), 100).is_err());
    Ok(())
}
