import { useEffect, useRef, useState } from 'react';
import { AudioLines, Mic, RotateCcw, Square, Upload } from 'lucide-react';
import { Notice, Waveform } from './ui';

const FORMATS = ['audio/webm;codecs=opus', 'audio/ogg;codecs=opus', 'audio/mp4', 'audio/webm'];

function clock(seconds) {
  return String(Math.floor(seconds / 60)).padStart(2, '0') + ':' + String(seconds % 60).padStart(2, '0');
}

function recordingExtension(type) {
  if (type.includes('mp4')) return 'm4a';
  if (type.includes('ogg')) return 'ogg';
  return 'webm';
}

export function Recorder({ file, chooseFile, disabled, maxSeconds, maxBytes }) {
  const [recording, setRecording] = useState(false);
  const [opening, setOpening] = useState(false);
  const [seconds, setSeconds] = useState(0);
  const [preview, setPreview] = useState('');
  const [error, setError] = useState(null);
  const device = useRef(null);
  const mounted = useRef(false);
  const input = useRef(null);

  function release(current) {
    window.clearInterval(current.clockTimer);
    window.clearTimeout(current.stopTimer);
    current.stream?.getTracks().forEach(track => track.stop());
  }

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      const current = device.current;
      device.current = null;
      if (current) {
        if (current.recorder?.state === 'recording') current.recorder.stop();
        release(current);
      }
    };
  }, []);

  useEffect(() => {
    if (!file) {
      setPreview('');
      return;
    }
    const url = URL.createObjectURL(file);
    setPreview(url);
    return () => URL.revokeObjectURL(url);
  }, [file]);

  function stop(current = device.current) {
    if (!current) return;
    if (current.recorder?.state === 'recording') current.recorder.stop();
    release(current);
    setRecording(false);
  }

  async function start() {
    if (!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder) {
      setError(new Error('Microphone recording is unavailable here. Upload an audio file to continue.'));
      return;
    }
    const current = {};
    device.current = current;
    setOpening(true);
    setError(null);
    setSeconds(0);
    try {
      current.stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1 } });
      if (!mounted.current || device.current !== current) {
        release(current);
        return;
      }
      const mimeType = FORMATS.find(type => MediaRecorder.isTypeSupported(type));
      const options = { audioBitsPerSecond: 64_000, ...(mimeType ? { mimeType } : {}) };
      const recorder = new MediaRecorder(current.stream, options);
      current.recorder = recorder;
      const chunks = [];
      let bytes = 0;
      let failed = false;
      recorder.ondataavailable = event => {
        if (event.data.size) {
          chunks.push(event.data);
          bytes += event.data.size;
          if (bytes > maxBytes && recorder.state === 'recording') stop(current);
        }
      };
      recorder.onerror = () => {
        if (!mounted.current || device.current !== current) return;
        failed = true;
        stop(current);
        setError(new Error('The recording was interrupted. Try again or upload an audio file.'));
      };
      recorder.onstop = () => {
        release(current);
        if (!mounted.current || device.current !== current) return;
        device.current = null;
        setRecording(false);
        if (failed) return;
        if (!bytes || bytes > maxBytes) {
          setError(new Error(bytes ? 'This recording is larger than 10 MB.' : 'No audio was captured. Try recording again.'));
          return;
        }
        const type = recorder.mimeType || chunks[0].type;
        chooseFile(new File(chunks, 'interview-answer.' + recordingExtension(type), { type }));
      };
      recorder.start(200);
      chooseFile(null);
      const started = performance.now();
      current.clockTimer = window.setInterval(() => {
        setSeconds(Math.min(maxSeconds, Math.floor((performance.now() - started) / 1000)));
      }, 100);
      current.stopTimer = window.setTimeout(() => stop(current), maxSeconds * 1000);
      setRecording(true);
    } catch {
      release(current);
      if (mounted.current && device.current === current) {
        device.current = null;
        setError(new Error('Could not access the microphone. Check your browser permissions or upload a file.'));
      }
    } finally {
      if (mounted.current) setOpening(false);
    }
  }

  function select(event) {
    const selected = event.target.files?.[0];
    event.target.value = '';
    if (!selected) return;
    if (!selected.size || selected.size > maxBytes) {
      setError(new Error(selected.size ? 'Choose a recording that is 10 MB or smaller.' : 'That audio file is empty.'));
      return;
    }
    setError(null);
    chooseFile(selected);
  }

  return (
    <div className="recorder">
      <Notice error={error} />
      {!file ? <div className={'record-surface' + (recording ? ' is-recording' : '')}>
        <Waveform className="record-wave" />
        <p className="record-clock" aria-label={'Recording time ' + clock(seconds)}>{clock(seconds)} <span>/ {clock(maxSeconds)}</span></p>
        {recording ? <button className="button record-stop" onClick={() => stop()}><Square size={16} fill="currentColor" /> Stop recording</button> :
          <button className="button primary" disabled={opening || disabled} onClick={start}><Mic size={17} />{opening ? 'Opening microphone…' : 'Start recording'}</button>}
      </div> : <div className="record-preview">
        <div className="preview-title"><AudioLines size={21} /><div><strong>{file.name}</strong><span>Ready to submit</span></div></div>
        {preview && <audio aria-label="Replay your answer" controls src={preview} />}
      </div>}
      <div className="record-controls">
        {file && <button className="button secondary compact" onClick={start} disabled={recording || opening || disabled}><RotateCcw size={15} />Record again</button>}
        <button className="button secondary compact" onClick={() => input.current?.click()} disabled={recording || opening || disabled}>
          <Upload size={16} />{file ? 'Choose another file' : 'Upload audio instead'}
        </button>
        <input ref={input} hidden type="file" accept="audio/*,.webm,.m4a,.mp3,.wav,.ogg,.flac,.mp4,.mpeg,.mpga" onChange={select} />
      </div>
    </div>
  );
}
