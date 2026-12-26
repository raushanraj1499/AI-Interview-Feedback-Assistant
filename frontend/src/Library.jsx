import { useState } from 'react';
import { ArrowRight, BookOpen, ChevronDown, Mic, Search, SlidersHorizontal } from 'lucide-react';
import { Link } from 'react-router-dom';
import { useRemote } from './session';
import { DIFFICULTIES, Difficulty, Empty, Loading, Notice, TOPICS, TopicIcon, Waveform } from './ui';

export function Library() {
  const questions = useRemote('/api/questions');
  const [topic, setTopic] = useState('');
  const [difficulty, setDifficulty] = useState('');
  const [search, setSearch] = useState('');
  const catalog = questions.data ?? [];
  const visible = catalog.filter(question => (
    (!topic || question.topic === topic) && (!difficulty || question.difficulty === difficulty) &&
    (question.title + ' ' + question.prompt).toLowerCase().includes(search.trim().toLowerCase())
  ));
  const featured = catalog.find(question => question.id === 'sql-indexes') ?? catalog[0];

  return (
    <div className="library">
      <div className="page-heading"><h1>Question library</h1><p>Pick a question and practice your answer out loud.</p></div>
      {featured && <section className="feature">
        <div className="feature-content">
          <span className="eyebrow"><Mic size={16} /> Start practicing</span>
          <h2>{featured.title}</h2>
          <p>{featured.prompt}</p>
          <Link className="button primary" to={'/practice/' + featured.id}>Practice this question <ArrowRight size={17} /></Link>
        </div>
        <Waveform className="feature-wave" />
      </section>}
      <section aria-label="Browse questions">
        <div className="section-head"><h2>Browse questions</h2>{questions.data && <span className="muted">{visible.length} {visible.length === 1 ? 'question' : 'questions'}</span>}</div>
        <div className="library-filters">
          <div className="topic-tabs" aria-label="Filter by topic">
            {['', ...TOPICS].map(value => <button key={value} aria-pressed={topic === value} onClick={() => setTopic(value)}>{value || 'All topics'}</button>)}
          </div>
          <div className="filter-right">
            <label className="input-icon search"><Search size={16} /><input aria-label="Search questions" placeholder="Search questions" value={search} onChange={event => setSearch(event.target.value)} /></label>
            <label className="input-icon select"><SlidersHorizontal size={16} /><select aria-label="Difficulty" value={difficulty} onChange={event => setDifficulty(event.target.value)}>
              <option value="">All levels</option>{DIFFICULTIES.map(level => <option key={level}>{level}</option>)}
            </select><ChevronDown size={14} /></label>
          </div>
        </div>
        {questions.loading && <Loading label="Loading questions…" />}
        <Notice error={questions.error} action={<button className="button secondary compact" onClick={questions.reload}>Retry</button>} />
        {questions.data && (visible.length ? <div className="question-grid">
          {visible.map(question => <Link className="question-card panel" key={question.id} to={'/practice/' + question.id}>
            <div className="question-card-top"><TopicIcon topic={question.topic} /><Difficulty value={question.difficulty} /></div>
            <div><h3>{question.title}</h3><p>{question.prompt}</p></div>
            <div className="question-card-foot"><span>{question.topic}</span><ArrowRight size={17} /></div>
          </Link>)}
        </div> : <Empty icon={BookOpen} title="No matching questions"><p>Try a different search, topic, or difficulty.</p>
          <button className="button secondary" onClick={() => { setTopic(''); setSearch(''); setDifficulty(''); }}>Clear filters</button></Empty>)}
      </section>
    </div>
  );
}
