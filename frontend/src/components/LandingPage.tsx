import { useEffect, useRef, useState, type FormEvent } from 'react';
import { ArrowRight, CornerDownLeft, GitBranch, Link2, Network, Pause, Play, Sparkles } from 'lucide-react';
import type { RepoSummary } from '../types/explorer';
import { useMediaQuery } from '../hooks/useMediaQuery';

interface Props {
  visible: boolean;
  busy: boolean;
  repos: RepoSummary[];
  error: string | null;
  onSubmit: (url: string) => void;
  onResume: (repoId: string) => void;
  onRetry: () => void;
}

export function normalizeRepositoryLink(raw: string): string {
  const value = raw.trim();
  if (!value) throw new Error('Paste a public GitHub repository link to get started.');
  let url: URL;
  try { url = new URL(/^(www\.)?github\.com\//i.test(value) ? `https://${value}` : value); }
  catch { throw new Error('Use a link like https://github.com/owner/repository.'); }
  const parts = url.pathname.replace(/\/+$/, '').split('/').slice(1);
  const [owner, repo, section, ...ref] = parts;
  if (url.protocol !== 'https:' || !['github.com', 'www.github.com'].includes(url.hostname) || url.username || url.password || url.port) {
    throw new Error('Use a public HTTPS GitHub repository link.');
  }
  if (!owner || !repo || !/^[a-z\d](?:[a-z\d-]{0,37}[a-z\d])?$/i.test(owner) || !/^[a-z\d_.-]+$/i.test(repo) || /^\.{1,2}$/.test(repo)) {
    throw new Error('Include both the owner and repository name.');
  }
  if (parts.length > 2 && (section !== 'tree' || !ref.length || ref.some(part => !part))) {
    throw new Error('Paste the repository home link or a link to one of its branches.');
  }
  url.hostname = 'github.com';
  url.search = ''; url.hash = '';
  return url.toString();
}

export function LandingPage({ visible, busy, repos, error, onSubmit, onResume, onRetry }: Props) {
  const [url, setUrl] = useState('');
  const [validation, setValidation] = useState<string | null>(null);
  const [paused, setPaused] = useState(false);
  const [playing, setPlaying] = useState(false);
  const [hasFrame, setHasFrame] = useState(false);
  const [hidden, setHidden] = useState(document.hidden);
  const video = useRef<HTMLVideoElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const reducedMotion = useMediaQuery('(prefers-reduced-motion: reduce)');
  const connection = (navigator as Navigator & { connection?: EventTarget & { saveData?: boolean } }).connection;
  const [saveData, setSaveData] = useState(Boolean(connection?.saveData));

  useEffect(() => {
    const updateVisibility = () => setHidden(document.hidden);
    const updateConnection = () => setSaveData(Boolean(connection?.saveData));
    document.addEventListener('visibilitychange', updateVisibility);
    connection?.addEventListener('change', updateConnection);
    return () => {
      document.removeEventListener('visibilitychange', updateVisibility);
      connection?.removeEventListener('change', updateConnection);
    };
  }, [connection]);

  useEffect(() => {
    const element = video.current;
    if (!element) return;
    let disposed = false;
    if (!visible || hidden || paused || reducedMotion || saveData || busy) {
      element.pause(); setPlaying(false);
      return;
    }
    element.muted = true;
    if (!element.getAttribute('src')) element.src = '/assets/repository-history.mp4';
    void element.play()?.then(() => {
      if (!disposed) { setPlaying(true); setHasFrame(true); }
    }).catch(() => { if (!disposed) setPlaying(false); });
    return () => { disposed = true; element.pause(); };
  }, [visible, hidden, paused, reducedMotion, saveData, busy]);

  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (busy) return;
    try {
      const normalized = normalizeRepositoryLink(url);
      setValidation(null);
      onSubmit(normalized);
    } catch (err) {
      setValidation(err instanceof Error ? err.message : 'Please check the repository link.');
      input.current?.focus();
    }
  };

  return (
    <div className="gw-landing" hidden={!visible}>
      <div className={`gw-ambient ${hasFrame && !reducedMotion && !saveData ? 'has-frame' : ''}`} aria-hidden="true">
        <video ref={video} muted loop playsInline preload="none" poster="/assets/repository-history-poster.webp" tabIndex={-1} disablePictureInPicture onError={() => { setHasFrame(false); setPlaying(false); }} />
      </div>
      <header className="gw-masthead"><div className="gw-wordmark"><GitBranch size={22} />GitWorld</div><span className="gw-tagline">A little context changes everything.</span></header>
      <main className="gw-entry" id="landing-main">
        <div className="gw-entry-mark" aria-hidden="true"><GitBranch size={25} /></div>
        <h1>Understand any<br /><span>repository.</span></h1>
        <p className="gw-subtitle">A link is all you need to start.<br />Discover the history and the thinking behind the code.</p>
        <form className="gw-repo-form" onSubmit={submit} noValidate aria-busy={busy}>
          <label className="sr-only" htmlFor="landing-repo">Public GitHub repository link</label>
          <div className={`gw-input-shell ${validation ? 'invalid' : ''}`}>
            <Link2 size={19} aria-hidden="true" />
            <input ref={input} id="landing-repo" type="text" inputMode="url" enterKeyHint="go" value={url} onChange={event => { setUrl(event.target.value); setValidation(null); }} placeholder="Paste a GitHub repository link" autoComplete="off" autoCapitalize="none" spellCheck={false} maxLength={2048} aria-invalid={Boolean(validation)} aria-describedby="landing-help landing-error" disabled={busy} />
            <button className="gw-submit" type="submit" disabled={busy} aria-label="Explore repository"><span>Enter</span><CornerDownLeft size={16} /></button>
          </div>
          <p className="gw-input-help" id="landing-help">Public GitHub repositories <span aria-hidden="true"> · </span> Press <strong>Enter</strong> to explore</p>
          <p className="gw-form-error" id="landing-error" role="status">{validation}</p>
        </form>
        <ul className="gw-features" aria-label="What you can explore"><li><GitBranch />Explore commit history</li><li><Network />Map dependencies</li><li><Sparkles />Ask your codebase</li></ul>
        {repos.length > 0 && <div className="gw-recent"><span>Pick up where you left off</span><div>{repos.slice(0, 3).map(repo => <button key={repo.id} type="button" disabled={busy} onClick={() => onResume(repo.id)} title={`${repo.owner}/${repo.name}`}><span>{repo.owner}/{repo.name}</span><ArrowRight size={13} /></button>)}</div></div>}
        {error && <div className="gw-connection-error" role="alert"><p>{error}</p><button type="button" onClick={onRetry}>Try connection again</button></div>}
      </main>
      <footer className="gw-landing-footer"><span>Your workspace runs locally. Explore public repositories.</span>{!reducedMotion && !saveData && <button type="button" className="gw-motion-control" onClick={() => { if (playing) { setPaused(true); } else { setPaused(false); video.current?.play().then(() => { setPlaying(true); setHasFrame(true); }).catch(() => setPlaying(false)); } }} aria-label={playing ? 'Pause background video' : 'Play background video'}>{playing ? <Pause size={12} /> : <Play size={12} />}{playing ? 'Pause background' : 'Play background'}</button>}</footer>
    </div>
  );
}
