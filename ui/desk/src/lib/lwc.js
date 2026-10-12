// lightweight-charts v5를 시안(v4 호출 모양)과 같은 모양으로 쓰기 위한 얇은 어댑터.
// v5: chart.addSeries(Kind, opts, paneIndex) · createSeriesMarkers(series, markers). 겹침 레이어(attachPrimitive)는 v5와 같다.
// paneIndex를 주면 그 칸(0 = 가격 칸)에 그린다. 칸마다 가격축이 따로라 보조지표가 가격 눈금을 공유하지 않는다.
import { createChart, CandlestickSeries, LineSeries, AreaSeries, HistogramSeries, BaselineSeries, createSeriesMarkers } from 'lightweight-charts';

function withMarkers(series) {
  let plugin = null;
  series.setMarkers = (markers) => {
    if (plugin) plugin.setMarkers(markers);
    else plugin = createSeriesMarkers(series, markers);
  };
  return series;
}

function wrap(chart) {
  chart.addCandlestickSeries = (o, pane) => withMarkers(chart.addSeries(CandlestickSeries, o, pane));
  chart.addLineSeries = (o, pane) => withMarkers(chart.addSeries(LineSeries, o, pane));
  chart.addAreaSeries = (o, pane) => withMarkers(chart.addSeries(AreaSeries, o, pane));
  chart.addHistogramSeries = (o, pane) => withMarkers(chart.addSeries(HistogramSeries, o, pane));
  chart.addBaselineSeries = (o, pane) => withMarkers(chart.addSeries(BaselineSeries, o, pane));
  return chart;
}

export const LightweightCharts = {
  createChart: (el, options) => wrap(createChart(el, { ...options, layout: { ...(options && options.layout), attributionLogo: false } })),
};
