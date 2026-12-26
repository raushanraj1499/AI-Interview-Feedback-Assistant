import { useState } from 'react';
import { ArrowRight, BookOpen, ChartNoAxesCombined, ChevronRight, Code2, Github, History, LockKeyhole, LogOut } from 'lucide-react';
import { Navigate, NavLink, Outlet, Route, Routes, useLocation } from 'react-router-dom';
import { useSession } from './session';
import { Brand, Loading, Notice, Waveform } from './ui';
import { Library } from './Library';
import { Attempt, QuestionPractice, FollowUpPractice, RepeatPractice } from './Practice';
import { Dashboard, HistoryPage } from './Progress';

const navigation = [
  { to: '/questions', label: 'Question library', icon: BookOpen },
  { to: '/dashboard', label: 'Dashboard', icon: ChartNoAxesCombined },
  { to: '/history', label: 'Attempt history', icon: History },
];

function SignIn() {
  const { client, setupError, reconnect } = useSession();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(() => {
    const params = new URLSearchParams(window.location.search || window.location.hash.slice(1));
    return params.has('error') ? new Error('GitHub sign-in didn’t finish. Try again.') : null;
  });

  async function signIn() {
    setBusy(true);
    setError(null);
    try {
      const { error: failure } = await client.auth.signInWithOAuth({
        provider: 'github', options: { redirectTo: window.location.origin + '/' },
      });
      if (failure) throw failure;
    } catch {
      setError(new Error('Could not start GitHub sign-in. Try again.'));
      setBusy(false);
    }
  }

  return (
    <main className="signin">
      <section className="signin-intro">
        <Brand linked={false} />
        <div className="signin-copy">
          <span className="eyebrow"><Code2 size={17} /> Technical interview practice</span>
          <h1>Think it through.<br /><em>Say it out loud.</em></h1>
          <p>Practice software interview questions and find out what landed, what you missed, and what to try next.</p>
        </div>
        <Waveform className="signin-wave" />
      </section>
      <section className="signin-action">
        <div className="signin-form">
          <div className="signin-mark"><LockKeyhole size={24} /></div>
          <h2>Your practice room</h2>
          <p>Sign in with GitHub to record answers and keep a private practice history.</p>
          <Notice error={setupError ?? error} />
          {setupError ? <button className="button primary signin-button" onClick={reconnect}>Retry connection <ArrowRight size={17} /></button> :
            <button className="button primary signin-button" disabled={busy || !client} onClick={signIn}>
              <Github size={19} />{busy ? 'Opening GitHub…' : 'Continue with GitHub'}<ArrowRight size={17} />
            </button>}
          <p className="privacy-copy">Audio and confirmed transcripts go to Groq for processing. You can delete saved attempts from your history.</p>
        </div>
      </section>
    </main>
  );
}

function Shell() {
  const { client, session } = useSession();
  const location = useLocation();
  const [signOutError, setSignOutError] = useState(null);
  const user = session.user.user_metadata;
  const name = user?.user_name ?? user?.preferred_username ?? user?.full_name ?? 'Your account';
  const section = navigation.find(item => location.pathname === item.to)?.label ??
    (location.pathname.startsWith('/practice') ? 'Practice' : 'Attempt');

  async function signOut() {
    const { error } = await client.auth.signOut({ scope: 'local' });
    if (error) setSignOutError(new Error('Could not sign out. Try again.'));
  }

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <Brand />
        <nav aria-label="Workspace">
          {navigation.map(({ to, label, icon: Icon }) =>
            <NavLink key={to} to={to} end><Icon size={18} /><span>{label}</span></NavLink>)}
        </nav>
        <div className="account">
          <span className="avatar" aria-hidden="true">{name.slice(0, 2).toUpperCase()}</span>
          <div><strong>{name}</strong><span>GitHub account</span></div>
          <button className="icon-button signout" title="Sign out" aria-label="Sign out" onClick={signOut}><LogOut size={17} /></button>
        </div>
      </aside>
      <div className="workspace">
        <header className="topbar"><span>Workspace</span><ChevronRight size={14} /><strong>{section}</strong></header>
        <main id="main-content" className="content">
          <Notice error={signOutError} />
          <Outlet />
        </main>
      </div>
    </div>
  );
}

export function App() {
  const { loading, session } = useSession();
  if (loading) return <main className="app-loading"><Brand linked={false} /><Loading label="Opening your workspace…" /></main>;
  if (!session) return <SignIn />;
  return (
    <Routes>
      <Route element={<Shell key={session.user.id} />}>
        <Route index element={<Navigate to="/questions" replace />} />
        <Route path="/questions" element={<Library />} />
        <Route path="/practice/:questionId" element={<QuestionPractice />} />
        <Route path="/practice/follow-up/:parent/:revision/:index" element={<FollowUpPractice />} />
        <Route path="/practice/repeat/:id" element={<RepeatPractice />} />
        <Route path="/attempts/:id" element={<Attempt />} />
        <Route path="/dashboard" element={<Dashboard />} />
        <Route path="/history" element={<HistoryPage />} />
        <Route path="*" element={<Navigate to="/questions" replace />} />
      </Route>
    </Routes>
  );
}
