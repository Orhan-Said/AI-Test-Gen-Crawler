'use client';

import { useEffect, useState } from 'react';
import ResultsTable from './ResultsTable';
import RunProgress from './RunProgress';
import { getResults, getStatus, startRun, type RunReport, type RunStatus } from '@/lib/api';

const POLL_MS = 1000;

export default function CrawlForm() {
  const [url, setUrl] = useState('');
  const [maxPages, setMaxPages] = useState(10);
  const [maxDepth, setMaxDepth] = useState(2);
  const [runId, setRunId] = useState<string | null>(null);
  const [status, setStatus] = useState<RunStatus | null>(null);
  const [report, setReport] = useState<RunReport | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!runId) return;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout>;

    const poll = async () => {
      try {
        const next = await getStatus(runId);
        if (stopped) return;
        setStatus(next);
        if (next.state === 'done') {
          const results = await getResults(runId);
          if (!stopped) setReport(results);
        } else if (next.state !== 'failed') {
          timer = setTimeout(poll, POLL_MS);
        }
      } catch (err) {
        if (!stopped) setError(err instanceof Error ? err.message : String(err));
      }
    };
    poll();
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [runId]);

  const running = status !== null && (status.state === 'queued' || status.state === 'running');

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setStatus(null);
    setReport(null);
    setRunId(null);
    try {
      const started = await startRun({ url, max_pages: maxPages, max_depth: maxDepth });
      setRunId(started.run_id);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not start the run');
    }
  };

  const inputClass =
    'mt-1 block w-full p-2 border border-gray-300 dark:border-gray-600 rounded-md focus:outline-none focus:ring-2 focus:ring-blue-500 bg-white dark:bg-gray-700 text-gray-900 dark:text-white';
  const labelClass = 'block text-sm font-medium text-gray-700 dark:text-gray-300';

  return (
    <div>
      <form onSubmit={handleSubmit} className="space-y-4">
        <div>
          <label htmlFor="url" className={labelClass}>
            Website URL
          </label>
          <input
            type="url"
            id="url"
            value={url}
            onChange={e => setUrl(e.target.value)}
            placeholder="https://example.com"
            className={inputClass}
            required
          />
        </div>
        <div className="grid grid-cols-2 gap-4">
          <div>
            <label htmlFor="max-pages" className={labelClass}>
              Max pages
            </label>
            <input
              type="number"
              id="max-pages"
              min={1}
              max={500}
              value={maxPages}
              onChange={e => setMaxPages(Number(e.target.value))}
              className={inputClass}
            />
          </div>
          <div>
            <label htmlFor="max-depth" className={labelClass}>
              Max depth
            </label>
            <input
              type="number"
              id="max-depth"
              min={0}
              max={10}
              value={maxDepth}
              onChange={e => setMaxDepth(Number(e.target.value))}
              className={inputClass}
            />
          </div>
        </div>
        <button
          type="submit"
          disabled={running}
          className="w-full bg-blue-600 dark:bg-blue-500 text-white p-2 rounded-md hover:bg-blue-700 dark:hover:bg-blue-600 transition disabled:opacity-60"
        >
          {running ? 'Running...' : 'Start crawling'}
        </button>
      </form>

      {error && (
        <div className="mt-4 p-2 bg-red-100 dark:bg-red-900/30 text-red-700 dark:text-red-400 rounded-md text-center">
          {error}
        </div>
      )}
      {status && <RunProgress status={status} />}
      {report && <ResultsTable report={report} />}
    </div>
  );
}
