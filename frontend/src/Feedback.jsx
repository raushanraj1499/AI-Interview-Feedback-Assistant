import { ArrowRight, Check, CircleDot, CircleMinus, CircleX, ListChecks, MessageSquareText, Target } from 'lucide-react';
import { Link } from 'react-router-dom';
import { DIMENSIONS, scoreLabel } from './ui';

const CONCEPTS = {
  covered: ['Covered', Check],
  partial: ['Partial', CircleDot],
  missing: ['Missing', CircleMinus],
  incorrect: ['Incorrect', CircleX],
};

function Evidence({ text }) {
  return text ? <blockquote>“{text}”</blockquote> : null;
}

export function Feedback({ attempt }) {
  const { evaluation, snapshot, id } = attempt;
  const { feedback } = evaluation;
  const conceptLabels = Object.fromEntries(snapshot.concepts.map(concept => [concept.id, concept.label]));

  return <section className="feedback">
    <div className="feedback-summary panel">
      <span className="feedback-icon"><Target size={24} /></span>
      <div><h2>Your feedback</h2><p>Based on transcript version {evaluation.transcript_revision}</p></div>
      <div className="overall"><span>Overall score</span><strong>{scoreLabel(evaluation.overall_score)} <small>/ 5</small></strong></div>
    </div>
    <div className="score-grid">
      {DIMENSIONS.map(([key, label, color]) => {
        const dimension = feedback[key];
        return <article key={key} className="panel score-card" style={{ '--dimension': color }}>
          <div className="score-heading"><h3>{label}</h3><strong>{dimension.score}<small> / 5</small></strong></div>
          <div className="score-meter" aria-hidden="true">{[1, 2, 3, 4, 5].map(value => <i key={value} className={value <= dimension.score ? 'filled' : ''} />)}</div>
          <p>{dimension.note}</p><Evidence text={dimension.excerpt} />
        </article>;
      })}
    </div>
    <div className="feedback-panels">
      <article className="panel feedback-panel">
        <h2><ListChecks size={20} /> Concept coverage</h2>
        <div className="concept-list">
          {feedback.concepts.map(concept => {
            const [label, Icon] = CONCEPTS[concept.status];
            return <div className="concept" key={concept.id}>
              <div className="concept-head"><h3>{conceptLabels[concept.id]}</h3><span className={'concept-status ' + concept.status}><Icon size={14} />{label}</span></div>
              <p>{concept.rationale}</p><Evidence text={concept.excerpt} />
            </div>;
          })}
        </div>
      </article>
      <article className="panel feedback-panel coaching">
        <h2><MessageSquareText size={20} /> Coaching notes</h2>
        {feedback.strengths.length > 0 && <><h3>What worked</h3><ul>{feedback.strengths.map((text, index) => <li key={index}>{text}</li>)}</ul></>}
        <h3>What to try next</h3><ol>{feedback.actions.map((text, index) => <li key={index}>{text}</li>)}</ol>
      </article>
    </div>
    <section className="follow-ups">
      <h2>Follow-up questions</h2>
      <div className="follow-grid">{feedback.follow_ups.map((follow, index) =>
        <Link className="panel follow-card" key={index} to={['/practice/follow-up', id, evaluation.transcript_revision, index].join('/')}>
          <div><strong>{follow.prompt}</strong><span>{follow.concept_ids.map(concept => conceptLabels[concept]).join(' · ')}</span></div><ArrowRight size={20} />
        </Link>)}</div>
    </section>
  </section>;
}
