import type { RunReport } from '@/lib/api';

export default function ResultsTable({ report }: { report: RunReport }) {
  const { summary } = report;
  return (
    <section className="mt-6 space-y-4">
      <dl className="grid grid-cols-2 sm:grid-cols-4 gap-3 text-center">
        {[
          ['Pages crawled', summary.pages_crawled],
          ['Tests generated', summary.tests_generated],
          ['Accepted', summary.accepted],
          ['Rejected', summary.rejected],
        ].map(([label, value]) => (
          <div key={label} className="p-3 rounded bg-gray-100 dark:bg-gray-700">
            <dt className="text-xs text-gray-600 dark:text-gray-300">{label}</dt>
            <dd className="text-xl font-semibold text-gray-900 dark:text-white">{value}</dd>
          </div>
        ))}
      </dl>
      <p className="text-sm text-gray-700 dark:text-gray-300">
        Review: {report.model ? `model ${report.model.name}` : 'local checks only (no API key)'}.
        Accepted files compile: {summary.accepted_files_compile}. Files are in{' '}
        <code className="font-mono break-all">{report.output_dir}</code>.
      </p>
      <div className="overflow-x-auto">
        <table className="w-full text-sm text-left">
          <thead className="text-gray-600 dark:text-gray-300">
            <tr>
              <th className="py-2 pr-3">Test</th>
              <th className="py-2 pr-3">Page</th>
              <th className="py-2 pr-3">Verdict</th>
              <th className="py-2">Reasons</th>
            </tr>
          </thead>
          <tbody className="text-gray-900 dark:text-gray-100">
            {report.tests.map(test => (
              <tr key={test.id} className="border-t border-gray-200 dark:border-gray-700 align-top">
                <td className="py-2 pr-3">{test.title}</td>
                <td className="py-2 pr-3 break-all">{new URL(test.page).pathname}</td>
                <td
                  className={`py-2 pr-3 font-medium ${
                    test.verdict === 'accept'
                      ? 'text-green-700 dark:text-green-400'
                      : 'text-red-700 dark:text-red-400'
                  }`}
                >
                  {test.verdict}
                </td>
                <td className="py-2">
                  {test.reasons.length ? test.reasons.join('; ') : 'all checks passed'}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
