import { useEffect, useRef, useState } from 'react';
import { ArrowLeft, ArrowRight, BarChart3, ChevronDown, History, Target, TrendingUp } from 'lucide-react';
import { Link } from 'react-router-dom';
import { useRemote } from './session';
import { dateLabel, DIMENSIONS, Empty, Loading, Notice, scoreLabel, STATES, TOPICS, TopicIcon } from './ui';

const DEFAULT_FILTER = { topic: '', date_from: '', date_to: '' };

function queryString(filters, cursor) {
  return new URLSearchParams(Object.entries({ ...filters, ...cursor }).filter(([, value]) => value)).toString();
}

function Filters({ value, onChange }) {
  function update(event) {
    onChange({ ...value, [event.target.name]: event.target.value });
  }
  return <div className="panel progress-filters">
    <label><span>Topic</span><span className="input-icon select"><select value={value.topic} name="topic" onChange={update}><option value="">All topics</option>{TOPICS.map(topic => <option key={topic}>{topic}</option>)}</select><ChevronDown size={15} /></span></label>
    <label><span>From</span><input type="date" name="date_from" value={value.date_from} max={value.date_to || undefined} onChange={update} /></label>
    <label><span>Through</span><input type="date" name="date_to" value={value.date_to} min={value.date_from || undefined} onChange={update} /></label>
    {Object.values(value).some(Boolean) && <button className="button secondary compact" onClick={() => onChange(DEFAULT_FILTER)}>Clear filters</button>}
  </div>;
}

function AttemptRows({ rows }) {
  return <div className="attempt-list">{rows.map(attempt =>
    <Link className="attempt-row" to={'/attempts/' + attempt.id} key={attempt.id}>
      <TopicIcon topic={attempt.topic} />
      <div className="attempt-row-title"><strong>{attempt.title}{attempt.is_follow_up && <span> · Follow-up</span>}</strong><span>{attempt.topic} · {dateLabel(attempt.created_at)}</span></div>
      <span className={'attempt-status' + (attempt.state === 'complete' ? ' done' : '')}>{STATES[attempt.state]}</span>
      {attempt.overall_score !== null && <strong className="row-score">{scoreLabel(attempt.overall_score)} <small>/ 5</small></strong>}
      <ArrowRight size={17} className="row-arrow" />
    </Link>)}</div>;
}

export function HistoryPage() {
  const [filters, setFilters] = useState(DEFAULT_FILTER);
  const [pages, setPages] = useState([null]);
  const history = useRemote('/api/attempts?' + queryString(filters, pages.at(-1)));
  const rows = history.data?.items ?? [];

  return <div>
    <div className="page-heading"><h1>Attempt history</h1><p>Open an attempt to review your answer, see feedback, or finish a saved step.</p></div>
    <Filters value={filters} onChange={next => { setFilters(next); setPages([null]); }} />
    {history.loading && <Loading label="Loading attempts…" />}
    <Notice error={history.error} action={<button className="button secondary compact" onClick={history.reload}>Retry</button>} />
    {history.data && (rows.length ? <section className="panel history-table" aria-label="Your attempts"><AttemptRows rows={rows} /></section> :
      <Empty icon={History} title="No attempts in this view"><p>Try adjusting your filters or choose a question to practice.</p><Link className="button primary" to="/questions">Browse questions<ArrowRight size={16} /></Link></Empty>)}
    <div className="pagination">
      {pages.length > 1 && <button className="button secondary" onClick={() => setPages(current => current.slice(0, -1))}><ArrowLeft size={16} />Previous page</button>}
      {history.data?.next && <button className="button secondary" onClick={() => setPages(current => [...current, history.data.next])}>Next page<ArrowRight size={16} /></button>}
    </div>
  </div>;
}

function TrendChart({ data }) {
  const canvas = useRef(null);
  useEffect(() => {
    const element = canvas.current;
    const context = element.getContext('2d');
    if (!context) return undefined;

    function draw() {
      const width = element.clientWidth;
      const height = element.clientHeight;
      const ratio = window.devicePixelRatio || 1;
      element.width = width * ratio;
      element.height = height * ratio;
      context.scale(ratio, ratio);
      const left = 26;
      const right = width - 12;
      const top = 12;
      const bottom = height - 18;
      const x = index => data.length === 1 ? (left + right) / 2 : left + index * (right - left) / (data.length - 1);
      const y = score => top + (5 - score) * (bottom - top) / 4;
      context.font = '12px Manrope Variable, sans-serif';
      for (let score = 1; score <= 5; score += 1) {
        context.fillStyle = '#a9b4ad';
        context.fillText(score, 3, y(score) + 4);
        context.strokeStyle = '#303a35';
        context.beginPath();
        context.moveTo(left, y(score));
        context.lineTo(right, y(score));
        context.stroke();
      }
      DIMENSIONS.forEach(([key, , color], series) => {
        context.strokeStyle = color;
        context.fillStyle = color;
        context.lineWidth = 2;
        context.setLineDash(series === 1 ? [5, 4] : series === 2 ? [2, 4] : []);
        context.beginPath();
        data.forEach((row, index) => {
          if (index === 0) context.moveTo(x(index), y(row[key]));
          else context.lineTo(x(index), y(row[key]));
        });
        context.stroke();
        context.setLineDash([]);
        data.forEach((row, index) => {
          context.beginPath();
          context.arc(x(index), y(row[key]), 3.2, 0, Math.PI * 2);
          context.fill();
        });
      });
    }
    const observer = new ResizeObserver(draw);
    observer.observe(element);
    draw();
    return () => observer.disconnect();
  }, [data]);

  return <div className="trend-plot">
    <canvas ref={canvas} aria-label="Practice scores from 1 to 5. The underlying scores are available in the table below." role="img" />
    <div className="trend-dates"><span>{dateLabel(data[0].created_at)}</span>{data.length > 1 && <span>{dateLabel(data.at(-1).created_at)}</span>}</div>
    <div className="chart-legend">{DIMENSIONS.map(([key, label, color]) => <span key={key}><i style={{ background: color }} />{label}</span>)}</div>
    <details className="trend-data"><summary>View chart data</summary><div className="table-scroll"><table>
      <thead><tr><th scope="col">Attempt</th>{DIMENSIONS.map(([key, label]) => <th key={key} scope="col">{label}</th>)}</tr></thead>
      <tbody>{data.map(row => <tr key={row.id}><th scope="row"><Link to={'/attempts/' + row.id}>{dateLabel(row.created_at)}</Link></th>{DIMENSIONS.map(([key]) => <td key={key}>{row[key]}</td>)}</tr>)}</tbody>
    </table></div></details>
  </div>;
}

export function Dashboard() {
  const [filters, setFilters] = useState(DEFAULT_FILTER);
  const result = useRemote('/api/dashboard?' + queryString(filters));
  const data = result.data;
  const stats = [['overall', 'Overall average', '#e8f6b6'], ...DIMENSIONS];

  return <div>
    <div className="page-heading"><h1>Dashboard</h1><p>See how your scores change and what to focus on next.</p></div>
    <Filters value={filters} onChange={setFilters} />
    {result.loading && <Loading label="Loading your progress…" />}
    <Notice error={result.error} action={<button className="button secondary compact" onClick={result.reload}>Retry</button>} />
    {data && (data.count ? <>
      <div className="stat-grid">{stats.map(([key, label, color]) => <article className="stat panel" key={key} style={{ '--dimension': color }}>
        <h2>{label}</h2><strong>{scoreLabel(key === 'overall' ? data.overall : data.averages[key])} <small>/ 5</small></strong><p>{data.count} completed {data.count === 1 ? 'attempt' : 'attempts'}</p>
      </article>)}</div>
      <div className="dashboard-grid">
        <section className="panel dashboard-panel">
          <div className="section-head"><h2><TrendingUp size={21} /> Score trends</h2><span className="muted">{data.trend.length} of {data.count} attempts</span></div>
          <TrendChart data={data.trend} />
        </section>
        <section className="panel dashboard-panel">
          <div className="section-head"><h2><Target size={21} /> Recurring gaps</h2></div>
          {data.recurring_gaps.length ? <ul className="gap-list">{data.recurring_gaps.map(gap => <li key={gap.id}>
            <div><strong>{gap.label}</strong><span>{gap.gaps} of {gap.applicable}</span></div>
            <progress value={gap.gaps} max={gap.applicable} aria-label={gap.label + ' gap frequency'} />
          </li>)}</ul> : <p className="muted">Concepts appear here when they need work in at least two attempts.</p>}
        </section>
      </div>
      <section className="panel dashboard-panel recent-panel">
        <div className="section-head"><h2>Recent reviews</h2><Link to="/history">View history <ArrowRight size={16} /></Link></div>
        <AttemptRows rows={data.recent} />
      </section>
    </> : <Empty icon={BarChart3} title="No scored attempts in this view"><p>Complete an attempt to see your scores, or try a different filter.</p><Link className="button primary" to="/questions">Find a question<ArrowRight size={16} /></Link></Empty>)}
  </div>;
}
