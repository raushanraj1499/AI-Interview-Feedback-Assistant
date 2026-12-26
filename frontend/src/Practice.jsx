import { useEffect, useRef, useState } from 'react';
import { ArrowLeft, ArrowRight, CircleCheck, FileText, LoaderCircle, Mic, RotateCcw, Trash2 } from 'lucide-react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { Feedback } from './Feedback';
import { Recorder } from './Recorder';
import { useRemote, useSession } from './session';
import { Difficulty, Empty, Loading, Notice, STATES, TopicIcon, dateLabel, retryTime, useRetryDelay } from './ui';

const PROCESSING = ['uploading', 'transcribing', 'evaluating'];

function Back({ to = '/questions', children = 'Question library' }) {
  return <Link className="back-link" to={to}><ArrowLeft size={16} />{children}</Link>;
}

function Prompt({ question, followUp }) {
  return <div className="panel practice-prompt">
    <div className="prompt-meta"><TopicIcon topic={question.topic} /><span>{question.topic}</span><Difficulty value={question.difficulty} />{followUp && <span className="pill follow-pill">Follow-up</span>}</div>
    <h2>{question.prompt}</h2>
    {followUp && question.original_prompt && <p>Original question · {question.original_prompt}</p>}
  </div>;
}

function ProgressSteps({ current }) {
  const steps = ['Record', 'Review transcript', 'Get feedback'];
  return <ol className="practice-steps" aria-label="Practice steps">
    {steps.map((label, index) => <li key={label} className={index < current ? 'past' : index === current ? 'current' : ''} aria-current={index === current ? 'step' : undefined}>
      <span>{index < current ? <CircleCheck size={17} /> : index + 1}</span>{label}
    </li>)}
  </ol>;
}

function Capture({ question, reference, followUp = false }) {
  const { api, config } = useSession();
  const navigate = useNavigate();
  const [file, setFile] = useState(null);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  const submission = useRef(null);
  const wait = useRetryDelay(error?.retryAt);

  function chooseFile(value) {
    setFile(value);
    setError(null);
    submission.current = null;
  }

  async function submit() {
    setBusy(true);
    setError(null);
    try {
      submission.current ??= crypto.randomUUID();
      const form = new FormData();
      form.set('submission_key', submission.current);
      form.set('audio', file);
      for (const [key, value] of Object.entries(reference)) form.set(key, value);
      const attempt = await api('/api/attempts', { method: 'POST', body: form });
      navigate('/attempts/' + attempt.id, { replace: true });
    } catch (failure) {
      setError(failure);
    } finally {
      setBusy(false);
    }
  }

  return <div className="practice-page">
    <Back />
    <div className="page-heading"><h1>{followUp ? 'Practice a follow-up' : 'Practice an answer'}</h1><p>{question.title}</p></div>
    <ProgressSteps current={0} />
    <Prompt question={question} followUp={followUp} />
    <section className="panel practice-panel">
      <div className="section-head"><h2>Record your answer</h2><span className="muted">Up to 3 min · 10 MB</span></div>
      <Recorder file={file} chooseFile={chooseFile} disabled={busy} maxSeconds={config.audio_seconds} maxBytes={config.audio_bytes} />
      <Notice error={error} />
      <div className="practice-actions">
        <p>Audio is sent to Groq for transcription.</p>
        <button className="button primary" onClick={submit} disabled={!file || busy || wait}>{busy ? 'Submitting…' : 'Get transcript'}<ArrowRight size={17} /></button>
      </div>
    </section>
  </div>;
}

export function QuestionPractice() {
  const { questionId } = useParams();
  const questions = useRemote('/api/questions');
  if (questions.loading) return <Loading />;
  if (questions.error) return <Notice error={questions.error} action={<button className="button secondary" onClick={questions.reload}>Retry</button>} />;
  const question = questions.data?.find(item => item.id === questionId);
  if (!question) return <Empty icon={Mic} title="Question unavailable"><Back /></Empty>;
  return <Capture key={questionId} question={question} reference={{ question_id: questionId }} />;
}

export function FollowUpPractice() {
  const { parent, revision, index } = useParams();
  const previous = useRemote('/api/attempts/' + parent + '?evaluation_revision=' + encodeURIComponent(revision));
  if (previous.loading) return <Loading />;
  if (previous.error) return <Notice error={previous.error} action={<Back />} />;
  const follow = previous.data?.evaluation?.feedback.follow_ups[Number(index)];
  if (!follow) return <Empty icon={Mic} title="Follow-up unavailable"><Back /></Empty>;
  const question = { ...previous.data.snapshot, prompt: follow.prompt };
  return <Capture key={[parent, revision, index].join('/')} question={question} followUp
    reference={{ parent_id: parent, follow_up_revision: revision, follow_up_index: index }} />;
}

export function RepeatPractice() {
  const { id } = useParams();
  const previous = useRemote('/api/attempts/' + id);
  if (previous.loading) return <Loading />;
  if (previous.error) return <Notice error={previous.error} action={<Back />} />;
  if (!previous.data) return null;
  const question = previous.data.snapshot;
  return <Capture key={id} question={question} followUp={question.prompt !== question.original_prompt}
    reference={{ repeat_attempt_id: id }} />;
}

function TranscriptEditor({ attempt, onSave, busy, error }) {
  const { config } = useSession();
  const [value, setValue] = useState(attempt.transcript ?? '');
  const bytes = new TextEncoder().encode(value.trim()).length;
  const oversized = bytes > config.transcript_bytes;
  const valid = /\p{L}/u.test(value) && !oversized;
  const changes = value.trim() !== attempt.transcript;
  const wait = useRetryDelay(error?.retryAt);
  return <section className="panel practice-panel transcript-panel">
    <div className="section-head"><h2><FileText size={21} /> Review your transcript</h2></div>
    <p>Correct any misheard terms before asking for feedback.</p>
    <label className="sr-only" htmlFor="transcript">Answer transcript</label>
    <textarea id="transcript" value={value} disabled={busy} onChange={event => setValue(event.target.value)} rows={7} />
    {oversized && <span role="status" className="field-error">Shorten to {config.transcript_bytes.toLocaleString()} UTF-8 bytes ({bytes.toLocaleString()} currently).</span>}
    <Notice error={error} />
    <div className="practice-actions">
      <p>Feedback is based on the transcript you confirm.</p>
      <div className="action-group">
        <button className="button secondary" disabled={busy || !valid || !changes} onClick={() => onSave(value, false)}>Save edits</button>
        <button className="button primary" disabled={busy || !valid || (wait && !changes)} onClick={() => onSave(value, true)}>{busy ? 'Saving…' : 'Confirm and get feedback'}<ArrowRight size={17} /></button>
      </div>
    </div>
  </section>;
}

function AttemptScreen({ id }) {
  const { api } = useSession();
  const navigate = useNavigate();
  const [attempt, setAttempt] = useState(null);
  const [readError, setReadError] = useState(null);
  const [actionError, setActionError] = useState(null);
  const [busy, setBusy] = useState(false);
  const [edit, setEdit] = useState(false);
  const [version, setVersion] = useState(0);
  const [showFeedback, setShowFeedback] = useState(false);
  const confirm = useRef(null);
  const path = '/api/attempts/' + id;
  const waiting = PROCESSING.includes(attempt?.state);
  const retryDelay = useRetryDelay(attempt?.error?.retry_at ?? actionError?.retryAt);

  useEffect(() => {
    if (attempt && !waiting) return undefined;
    const controller = new AbortController();
    let timer;
    async function check() {
      try {
        const next = await api(path, { signal: controller.signal });
        if (controller.signal.aborted) return;
        setAttempt(next);
        setReadError(null);
        if (PROCESSING.includes(next.state)) timer = window.setTimeout(check, 1800);
      } catch (error) {
        if (controller.signal.aborted) return;
        setReadError(error);
        if (waiting && error.code !== 'not_found' && error.code !== 'sign_in') {
          timer = window.setTimeout(check, 4000);
        }
      }
    }
    check();
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [api, path, waiting, Boolean(attempt), version]);

  async function save(text, evaluate) {
    setBusy(true);
    setActionError(null);
    try {
      let current = attempt;
      if (text.trim() !== attempt.transcript) {
        current = await api(path + '/transcript', {
          method: 'PUT', body: JSON.stringify({ transcript: text, base_revision: attempt.transcript_revision }),
        });
        setAttempt(current);
      }
      if (evaluate) {
        current = await api(path + '/evaluate', {
          method: 'POST', body: JSON.stringify({ revision: current.transcript_revision }),
        });
        setAttempt(current);
        setEdit(false);
      } else if (current.state === 'complete') setEdit(false);
    } catch (error) {
      setActionError(error);
    } finally {
      setBusy(false);
    }
  }

  async function retry() {
    setBusy(true);
    setActionError(null);
    try {
      setAttempt(await api(path + '/retry', { method: 'POST' }));
      setEdit(false);
    } catch (error) {
      setActionError(error);
    } finally {
      setBusy(false);
    }
  }

  async function remove() {
    confirm.current?.close();
    setBusy(true);
    setActionError(null);
    try {
      await api(path, { method: 'DELETE' });
      navigate('/history', { replace: true });
    } catch (error) {
      setActionError(error);
    } finally {
      setBusy(false);
    }
  }

  if (!attempt) return readError ? <Notice error={readError} action={<button className="button secondary" onClick={() => setVersion(value => value + 1)}>Retry</button>} /> : <Loading />;
  const { snapshot, state, evaluation } = attempt;
  const transcriptStep = ['transcript_ready', 'evaluation_failed'].includes(state);
  const showEditor = transcriptStep || (state === 'complete' && edit);
  const feedbackCurrent = state === 'complete' && !edit;
  const repeatPath = '/practice/repeat/' + id;

  return <div className="practice-page">
    <Back to="/history">Attempt history</Back>
    <div className="page-heading attempt-heading"><div><h1>{snapshot.title}</h1><p>{dateLabel(attempt.created_at)} · {STATES[state]}</p></div>
      <button className="button secondary compact delete-button" onClick={() => confirm.current?.showModal()} disabled={busy}><Trash2 size={16} />Delete attempt</button>
    </div>
    <ProgressSteps current={state === 'complete' || state === 'evaluating' ? 2 : attempt.transcript ? 1 : 0} />
    <Prompt question={snapshot} followUp={snapshot.prompt !== snapshot.original_prompt} />
    <Notice error={readError} />
    {waiting && <div className="panel processing" role="status"><LoaderCircle className="spin" size={27} /><div>
      <h2>{state === 'evaluating' ? 'Reviewing your answer' : 'Preparing your transcript'}</h2>
      <p>{attempt.error?.retry_at && retryDelay ? 'The shared allowance resets at ' + retryTime(attempt.error.retry_at) + '. Processing will resume automatically.' : 'You can return to this attempt from your history.'}</p></div></div>}
    {!waiting && <Notice error={attempt.error} />}
    {!showEditor && <Notice error={actionError} />}
    {attempt.can_retry && <button className="button primary retry-step" disabled={busy || retryDelay} onClick={retry}><RotateCcw size={16} />{state === 'evaluation_failed' ? 'Retry feedback' : 'Retry transcription'}</button>}
    {state === 'transcription_failed' && <Link className={attempt.can_retry ? 'button secondary retry-step' : 'button primary retry-step'} to={repeatPath}><Mic size={16} />Record or upload again</Link>}
    {showEditor && <TranscriptEditor key={attempt.transcript_revision} attempt={attempt} onSave={save} busy={busy} error={actionError} />}
    {evaluation && !feedbackCurrent && <button className="button secondary previous-review" onClick={() => setShowFeedback(value => !value)}>
      {showFeedback ? 'Hide' : 'Show'} saved feedback
    </button>}
    {evaluation && (feedbackCurrent || showFeedback) && <Feedback attempt={attempt} />}
    {feedbackCurrent && <div className="review-actions">
      <details className="panel reviewed-transcript"><summary>Read the scored transcript</summary><p>{evaluation.transcript}</p></details>
      <div className="action-group"><button className="button secondary" onClick={() => setEdit(true)}>Edit transcript</button><Link className="button secondary" to={repeatPath}><RotateCcw size={16} />Practice again</Link></div>
    </div>}
    {state === 'complete' && edit && <button className="button secondary" onClick={() => setEdit(false)}>Back to feedback</button>}
    <dialog ref={confirm} className="delete-dialog" aria-labelledby="delete-title">
      <h2 id="delete-title">Delete this attempt?</h2>
      <p>The transcript, feedback, and any pending audio for this attempt will be removed.</p>
      <form method="dialog" className="action-group">
        <button className="button secondary" autoFocus>Cancel</button>
        <button className="button danger" type="button" onClick={remove}>Delete attempt</button>
      </form>
    </dialog>
  </div>;
}

export function Attempt() {
  const { id } = useParams();
  return <AttemptScreen id={id} key={id} />;
}
