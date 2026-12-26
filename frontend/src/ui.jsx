import { useEffect, useState } from 'react';
import { AudioLines, Braces, CircleAlert, Database, Layers3, LoaderCircle, Network } from 'lucide-react';
import { Link } from 'react-router-dom';

export const TOPICS = ['Python', 'SQL', 'APIs', 'Systems'];
export const DIFFICULTIES = ['Foundational', 'Intermediate', 'Advanced'];
export const DIMENSIONS = [
  ['relevance', 'Relevance', '#dcf581'],
  ['technical_coverage', 'Technical coverage', '#75ddc7'],
  ['communication_clarity', 'Communication clarity', '#c2a8fb'],
];
export const STATES = {
  uploading: 'Saving audio', transcribing: 'Transcribing', transcription_failed: 'Recording needs attention',
  transcript_ready: 'Ready to review', evaluating: 'Reviewing answer', evaluation_failed: 'Feedback needs attention',
  complete: 'Complete',
};

const topicIcons = { Python: Braces, SQL: Database, APIs: Network, Systems: Layers3 };
export const retryTime = value => value ? new Intl.DateTimeFormat(undefined, {
  dateStyle: 'medium', timeStyle: 'short',
}).format(new Date(value)) : '';
export const dateLabel = value => new Intl.DateTimeFormat(undefined, {
  month: 'short', day: 'numeric', year: 'numeric',
}).format(new Date(value));
export const scoreLabel = value => Number(value).toFixed(1);

export function Brand({ linked = true }) {
  const brand = <><span className="brand-icon"><AudioLines size={21} strokeWidth={2.3} /></span><span>Interview Room</span></>;
  return linked ? <Link className="brand" to="/questions">{brand}</Link> : <div className="brand">{brand}</div>;
}

export function TopicIcon({ topic, small = false }) {
  const Icon = topicIcons[topic] ?? Layers3;
  return <span className={'topic-icon topic-' + topic?.toLowerCase() + (small ? ' topic-small' : '')}><Icon size={small ? 16 : 20} /></span>;
}

export function Difficulty({ value }) {
  return <span className={'pill difficulty-' + value?.toLowerCase()}><i />{value}</span>;
}

export function Notice({ error, action }) {
  if (!error) return null;
  const retry = error.retryAt ?? error.retry_at;
  return (
    <div className="notice" role="alert">
      <CircleAlert size={19} />
      <div><p>{error.message}</p>{retry && <p className="muted">Try again after {retryTime(retry)}.</p>}</div>
      {action}
    </div>
  );
}

export function Loading({ label = 'Loading…' }) {
  return <div className="loading" role="status"><LoaderCircle className="spin" size={22} />{label}</div>;
}

export function Empty({ icon: Icon, title, children }) {
  return <div className="empty panel">{Icon && <span className="empty-icon"><Icon size={23} /></span>}<h2>{title}</h2>{children}</div>;
}

export function Waveform({ className = '' }) {
  const pattern = [6, 12, 10, 28, 16, 42, 24, 62, 41, 22, 48, 74, 92, 69, 36, 67, 102, 124, 94, 68, 43, 76, 109, 84, 57, 24, 62, 84, 49, 30, 19, 43, 31, 18, 26, 14, 8, 14, 5];
  return <div className={'waveform ' + className} aria-hidden="true">{pattern.map((height, index) =>
    <span key={index} style={{ '--height': height + 'px', '--opacity': 0.3 + height / 185 }} />)}</div>;
}

export function useRetryDelay(retryAt) {
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    if (!retryAt) return;
    const remaining = new Date(retryAt).getTime() - Date.now();
    if (remaining <= 0) return;
    const timer = window.setTimeout(() => setNow(Date.now()), Math.min(remaining + 50, 2_147_000_000));
    return () => window.clearTimeout(timer);
  }, [retryAt, now]);
  return Boolean(retryAt && new Date(retryAt).getTime() > Math.max(now, Date.now()));
}
