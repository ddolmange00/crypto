from datetime import datetime, timedelta, timezone
import csv
import io
import json
import sqlite3

import pytest

from auto_trade.storage.briefing_observations import BriefingObservationStore
from dashboard.crypto_reader import _read_macro_history, _read_hyperliquid_history
from scripts.macro.fetch_macro_releases import build_monthly_history, collect_monthly_history

NOW = datetime(2026, 9, 10, tzinfo=timezone.utc)


def csv_bytes(series, rows):
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(['observation_date', series])
    writer.writerows(rows)
    return output.getvalue().encode()


def test_monthly_math_uses_calendar_lags_and_keeps_missing_not_zero():
    raw = csv_bytes('CPIAUCNS', [('2024-01-01',100),('2024-02-01',101),
                              ('2025-01-01',110),('2025-02-01',111.1),('2025-04-01',120)])
    row = build_monthly_history(raw, kind='CPI', now=NOW)
    points = {p['period']:p for p in row['points']}
    assert points['2025-01']['actual'] == 10
    assert points['2025-02']['previous'] == 10
    assert points['2025-04']['actual'] is None
    assert points['2025-04']['previous'] is None
    assert points['2025-02']['previous_initial'] is None
    assert points['2025-02']['survey_consensus'] is None
    assert 'released_at_utc' not in row
    core = build_monthly_history(csv_bytes('CPILFESL',[('2024-12-01',100),('2025-01-01',101)]), kind='CORE_CPI_MOM', now=NOW)
    assert core['points'][-1]['actual'] == 1
    assert core['unit'] == '% MoM'


def test_monthly_capture_append_only_asof_and_live_table_unchanged(tmp_path):
    path = tmp_path/'history.sqlite3'
    store = BriefingObservationStore(path)
    row = build_monthly_history(csv_bytes('CPIAUCNS',[('1913-01-01',9.8),('1914-01-01',10)]),kind='CPI',now=NOW)
    assert store.capture_monthly_history(row)
    assert not store.capture_monthly_history(row)
    with pytest.raises(ValueError,match='immutable'):
        store.capture_monthly_history({**row,'label':'different'})
    assert not _read_macro_history(path,now=NOW-timedelta(seconds=1))['available']
    result = _read_macro_history(path,now=NOW)
    assert result['series'][0]['coverage']['start'] == '1913-01'
    assert store.latest_macro(as_of=NOW) == []


def test_monthly_collection_fetches_all_history_without_live_release_call(tmp_path):
    calls=[]
    def fetch(url):
        calls.append(url)
        from urllib.parse import urlparse, parse_qs
        series=parse_qs(urlparse(url).query)['id'][0]
        return csv_bytes(series,[('1913-01-01',100),('1914-01-01',101)])
    result=collect_monthly_history(tmp_path/'data.sqlite3',now=NOW,fetch_bytes=fetch)
    assert result['status'] == 'OK', result['errors']
    assert len(result['series']) == 6
    assert len(calls) == 6 and all('cosd=1913-01-01' in u for u in calls)


def test_history_reader_preserves_cohort_changes_coverage_and_capture_completion(tmp_path):
    path=tmp_path/'hl.sqlite3'
    with sqlite3.connect(path) as conn:
        conn.execute('CREATE TABLE hl_capture_runs(capture_id TEXT,captured_at REAL,cohort_digest TEXT,attempted_wallets INT,successful_wallets INT,capture_span_seconds REAL)')
        conn.execute('CREATE TABLE hl_consensus(capture_id TEXT,asset TEXT,payload_json TEXT)')
        for i,digest in enumerate(['a','a','b']):
            conn.execute('INSERT INTO hl_capture_runs VALUES(?,?,?,?,?,?)',(str(i),NOW.timestamp()+i*60,digest,10,10-i,5))
            conn.execute('INSERT INTO hl_consensus VALUES(?,?,?)',(str(i),'BTC',json.dumps({'long_notional':100+i,'short_notional':30,'net_notional':70+i,'notional_long_ratio':.77,'wallet_count':8})))
    before=_read_hyperliquid_history(path,now=NOW)
    assert not before['available']
    result=_read_hyperliquid_history(path,now=NOW+timedelta(minutes=3))
    assert [p['same_cohort_as_previous'] for p in result['history']] == [None,True,False]
    assert [p['coverage_ratio'] for p in result['history']] == [1,.9,.8]
    assert result['history'][2]['net_notional'] == 72
    assert '자금 유입' in result['note']


def test_missing_history_does_not_create_files(tmp_path):
    path=tmp_path/'absent.sqlite3'
    assert not _read_macro_history(path)['available']
    assert not _read_hyperliquid_history(path)['available']
    assert not path.exists()


@pytest.mark.parametrize('rows', [[('2025-01-01',1),('2025-01-01',2)], [('2025-01-02',1)], [('2027-01-01',1)]])
def test_invalid_monthly_dates_rejected(rows):
    with pytest.raises(ValueError):
        build_monthly_history(csv_bytes('CPIAUCNS',rows),kind='CPI',now=NOW)


@pytest.mark.parametrize('kind,series,unit,values,expected', [
    ('NFP','PAYEMS','thousand',[100000,100120,100080],[None,120,-40]),
    ('UNEMPLOYMENT','UNRATE','%',[4.2,4.1,4.3],[4.2,4.1,4.3]),
    ('AVERAGE_HOURLY_EARNINGS_MOM','CES0500000003','% MoM',[30,33,36.3],[None,10,10]),
    ('FED_FUNDS_EFFECTIVE','FEDFUNDS','%',[4.2,4.1,4.3],[4.2,4.1,4.3]),
])
def test_additional_official_monthly_units_and_transforms(kind,series,unit,values,expected):
    rows=[(f'2026-0{i+1}-01',value) for i,value in enumerate(values)]
    payload=build_monthly_history(csv_bytes(series,rows),kind=kind,now=NOW)
    assert payload['unit']==unit
    assert [p['actual'] for p in payload['points']]==expected
    assert payload['points'][-1]['previous']==expected[-2]
    assert all(p['survey_consensus'] is None for p in payload['points'])
    if kind=='FED_FUNDS_EFFECTIVE':
        assert '실효' in payload['label'] and 'FOMC' not in payload['label']


def test_payroll_gap_does_not_subtract_wrong_month():
    row=build_monthly_history(csv_bytes('PAYEMS',[('2026-01-01',100),('2026-03-01',150)]),kind='NFP',now=NOW)
    assert row['points'][-1]['actual'] is None


def _forecast_series(values):
    points=[]
    for index,value in enumerate(values):
        ordinal=2020*12+index
        points.append({'period':f'{ordinal//12:04d}-{ordinal%12+1:02d}','actual':value,'received_at_utc':NOW.isoformat()})
    return {'kind':'UNEMPLOYMENT','unit':'%','received_at_utc':NOW.isoformat(),'points':points}


def test_model_forecast_constant_baseline_and_period_boundary():
    from scripts.ops.desk_data import _macro_model_forecast
    result=_macro_model_forecast(_forecast_series([4.2]*72))
    assert result['available']
    assert result['method']=='NAIVE_LAST_MONTH'
    assert result['target_period']=='2026-01'
    assert result['trained_through']=='2025-12'
    assert result['value']==result['lower']==result['upper']==4.2
    assert result['training_count']==36 and result['validation_count']==12
    assert result['mae']==result['naive_mae']==0


def test_forecast_holdout_target_never_enters_own_fit_or_selection():
    from scripts.ops.desk_data import _macro_model_forecast
    values=[4+(-1)**index*.2+index*.002 for index in range(72)]
    before=_macro_model_forecast(_forecast_series(values))
    values[-1]=100
    after=_macro_model_forecast(_forecast_series(values))
    assert before['method']==after['method']
    assert before['validation']['selection_ar1_mae']==after['validation']['selection_ar1_mae']
    assert before['validation']['points'][-1]['prediction']==after['validation']['points'][-1]['prediction']
    assert after['mae']>before['mae']
    assert all(p['train_end_period']<p['period'] for p in after['validation']['points'])
    errors=[abs(p['prediction']-p['actual']) for p in before['validation']['points']]
    assert before['mae']==pytest.approx(sum(errors)/len(errors))
    assert before['lower']<=before['value']<=before['upper']


@pytest.mark.parametrize('case',['short','clock'])
def test_model_forecast_refuses_insufficient_or_unknown_basis(case):
    from scripts.ops.desk_data import _macro_model_forecast
    series=_forecast_series([4.2]*72)
    if case=='short': series['points']=series['points'][-59:]
    else:
        series['received_at_utc']=None
        for row in series['points']: row['received_at_utc']=None
    result=_macro_model_forecast(series)
    assert not result['available'] and result['reason']
    assert result['value'] is None and result['interval'] is None


@pytest.mark.parametrize('missing_kind',['null','absent','boolean'])
def test_forecast_uses_only_adjacent_pairs_across_multiple_segments(missing_kind):
    from scripts.ops.desk_data import _macro_model_forecast
    series=_forecast_series([4.2+index*.01 for index in range(72)])
    missing_period=series['points'][-12]['period']
    next_period=series['points'][-11]['period']
    if missing_kind=='absent': del series['points'][-12]
    else: series['points'][-12]['actual']=None if missing_kind=='null' else True
    before=json.dumps(series,sort_keys=True)
    result=_macro_model_forecast(series)
    assert result['available'] and result['sample_count']==69
    assert result['target_period']=='2026-01'
    assert json.dumps(series,sort_keys=True)==before
    for row in result['validation']['points']:
        assert row['period'] not in {missing_period,next_period}
        assert row['prior_period']<row['period']
        for prior,target in row['train_pair_periods']:
            year,month=map(int,prior.split('-'))
            ordinal=year*12+month
            assert target==f'{ordinal//12:04d}-{ordinal%12+1:02d}'
            assert missing_period not in (prior,target)
            assert target<row['period']


def test_forecast_and_observed_consensus_are_separate_fields():
    from scripts.ops.desk_data import macro_history_with_releases
    series=_forecast_series([4.2]*72)
    series['points'][-1]['survey_consensus']=4.1
    result=macro_history_with_releases({'series':[series]},[])['series'][0]
    assert result['points'][-1]['survey_consensus']==4.1
    assert result['model_forecast']['value']==4.2
    assert 'model_nowcast' not in result['points'][-1]


def test_partial_monthly_source_failure_retains_other_series(tmp_path):
    from urllib.parse import urlparse, parse_qs
    def fetch(url):
        series=parse_qs(urlparse(url).query)['id'][0]
        if series=='PAYEMS': raise OSError('fixture source unavailable')
        return csv_bytes(series,[('2025-01-01',100),('2025-02-01',101)])
    result=collect_monthly_history(tmp_path/'history.sqlite3',now=NOW,fetch_bytes=fetch)
    assert result['status']=='PARTIAL'
    assert len(result['series'])==5
    assert result['errors'][0]['kind']=='NFP'
    assert len(_read_macro_history(tmp_path/'history.sqlite3',now=NOW)['series'])==5


def test_monthly_cli_partial_failure_is_nonzero(tmp_path,monkeypatch,capsys):
    from scripts.macro import fetch_macro_releases as collector
    monkeypatch.setattr(collector,'collect_monthly_history',lambda path:{'status':'PARTIAL','errors':[{'kind':'NFP'}]})
    assert collector.main(['--monthly-history',str(tmp_path/'unused.sqlite3')])==1
    assert json.loads(capsys.readouterr().out)['status']=='PARTIAL'
    assert not (tmp_path/'unused.sqlite3').exists()


def _official_fixture(kind='CPI'):
    name='CPI Inflation' if kind=='CPI' else 'Core CPI Inflation'
    axis='Year-over-year percent change' if kind=='CPI' else 'Month-over-month percent change'
    return [{'chart':{'subcaption':'2026-8','yaxisname':axis,'_comment':'2026-09-10 00:00'},
             'categories':[{'category':[{'label':'09/09'},{'vline':'true','label':'event'},
                                        {'label':'09/10'},{'label':'09/11'}]}],
             'dataset':[{'seriesname':name,'data':[{'value':1},{'value':3.38},{'value':''}]},
                        {'seriesname':'Actual '+name,'data':[{'value':9}]*3}]}]


def test_official_nowcast_matches_target_unit_and_nonvline_index():
    from scripts.macro.fetch_macro_releases import build_official_nowcasts
    # Include both target periods rather than assuming the final chart is next release.
    charts=_official_fixture()
    later=json.loads(json.dumps(charts[0]))
    later['chart']['subcaption']='2026-9'
    later['dataset'][0]['data'][1]['value']=3.41
    charts.append(later)
    rows=build_official_nowcasts(json.dumps(charts).encode(),kind='CPI',now=NOW)
    assert [(row['target_period'],row['value']) for row in rows]==[('2026-08',3.38),('2026-09',3.41)]
    assert rows[0]['as_of_date']=='09/10'
    assert rows[0]['published_label']=='2026-09-10 00:00'
    assert rows[0]['publication_timezone'] is None
    assert rows[0]['classification']=='MODEL_NOWCAST'
    assert rows[0]['collected_at_utc']==NOW.isoformat()
    assert rows[0]['unit']=='% YoY'


@pytest.mark.parametrize('bad',['axis','length','duplicate'])
def test_official_nowcast_rejects_ambiguous_identity_and_alignment(bad):
    from scripts.macro.fetch_macro_releases import build_official_nowcasts
    charts=_official_fixture()
    if bad=='axis': charts[0]['chart']['yaxisname']='Month-over-month percent change'
    elif bad=='length': charts[0]['dataset'][0]['data'].append({'value':4})
    else: charts.append(charts[0])
    with pytest.raises(ValueError):
        build_official_nowcasts(json.dumps(charts).encode(),kind='CPI',now=NOW)


def test_optional_nowcast_failure_commits_history_and_surfaces_reason(tmp_path):
    from urllib.parse import urlparse,parse_qs
    def history(url):
        series=parse_qs(urlparse(url).query)['id'][0]
        return csv_bytes(series,[('2025-01-01',100),('2025-02-01',101)])
    def failed(url):
        raise OSError('fixture nowcast unavailable')
    db=tmp_path/'history.sqlite3'
    receipt=collect_monthly_history(db,now=NOW,fetch_bytes=history,nowcast_fetch_bytes=failed)
    assert receipt['status']=='PARTIAL' and len(receipt['series'])==6
    assert len(receipt['errors'])==2
    result=_read_macro_history(db,now=NOW)
    cpi=next(s for s in result['series'] if s['kind']=='CPI')
    assert cpi['official_nowcasts']==[]
    assert cpi['official_nowcast_health']['status']=='ERROR'
    assert 'fixture nowcast unavailable' in cpi['official_nowcast_health']['reason']


def test_official_nowcasts_survive_history_projection_without_overwriting_baseline():
    from scripts.ops.desk_data import macro_history_with_releases
    series=_forecast_series([4.2]*72)
    series['official_nowcasts']=[{'target_period':'2026-01','value':3.38,'classification':'MODEL_NOWCAST'}]
    result=macro_history_with_releases({'series':[series]},[])['series'][0]
    assert result['official_nowcasts']==series['official_nowcasts']
    assert result['model_forecast']['value']==4.2
