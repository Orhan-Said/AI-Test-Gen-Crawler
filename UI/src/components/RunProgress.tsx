import type { RunStatus } from '@/lib/api';

const STAGES = ['crawl', 'analyze', 'generate', 'compile', 'qa', 'recheck', 'write', 'push'];

export default function RunProgress({ status }: { status: RunStatus }) {
  const current = status.stage ? STAGES.indexOf(status.stage) : -1;
  const done = status.state === 'done';
  return (
    <section aria-live="polite" className="mt-6 space-y-3">
      <p className="text-sm text-gray-700 dark:text-gray-300">
        Run <code className="font-mono">{status.run_id.slice(0, 8)}</code>:{' '}
        <strong>{status.state}</strong>
        {status.state === 'running' && status.stage ? `, stage ${status.stage}` : ''}
      </p>
      <ol className="flex flex-wrap gap-2 text-xs">
        {STAGES.map((stage, index) => {
          const passed = done || index < current;
          const active = !done && index === current;
          return (
            <li
              key={stage}
              className={`px-2 py-1 rounded border ${
                passed
                  ? 'bg-green-100 border-green-300 text-green-800 dark:bg-green-900/30 dark:border-green-700 dark:text-green-300'
                  : active
                    ? 'bg-blue-100 border-blue-300 text-blue-800 dark:bg-blue-900/30 dark:border-blue-700 dark:text-blue-300'
                    : 'border-gray-300 text-gray-500 dark:border-gray-600 dark:text-gray-400'
              }`}
            >
              {stage}
            </li>
          );
        })}
      </ol>
      {status.error && (
        <p className="p-2 rounded bg-red-100 text-red-700 dark:bg-red-900/30 dark:text-red-400">
          {status.error}
        </p>
      )}
    </section>
  );
}
