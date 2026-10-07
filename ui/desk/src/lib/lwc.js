// lightweight-charts v5를 시안(v4 호출 모양)과 같은 모양으로 쓰기 위한 얇은 어댑터.
// v5: chart.addSeries(Kind, opts) · createSeriesMarkers(series, markers). 겹침 레이어(attachPrimitive)는 v5와 같다.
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
  chart.addCandlestickSeries = (o) => withMarkers(chart.addSeries(CandlestickSeries, o));
  chart.addLineSeries = (o) => withMarkers(chart.addSeries(LineSeries, o));
  chart.addAreaSeries = (o) => withMarkers(chart.addSeries(AreaSeries, o));
  chart.addHistogramSeries = (o) => withMarkers(chart.addSeries(HistogramSeries, o));
  chart.addBaselineSeries = (o) => withMarkers(chart.addSeries(BaselineSeries, o));
  return chart;
}

export const LightweightCharts = {
  createChart: (el, options) => wrap(createChart(el, { ...options, layout: { ...(options && options.layout), attributionLogo: false } })),
};
