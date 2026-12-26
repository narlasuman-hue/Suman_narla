import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { FiChevronRight, FiDownload, FiUpload } from 'react-icons/fi';
import toast from 'react-hot-toast';
import { collectJobFailures, getRecurringIncidents, RecurringReport } from '../services/api';
import ImportIncidents from '../components/ImportIncidents';
import { formatDay, IssueStatusBadge, needsAction } from '../components/issueBadges';

type Filter = 'ACTION' | 'FIX' | 'ALL';

const PERIODS = [30, 90, 180, 365];
const DEFAULT_DAYS = 90;
const SECONDARY =
  'flex h-9 items-center gap-2 rounded-lg border border-gray-300 bg-white px-3.5 text-sm font-medium text-gray-800 hover:bg-gray-50 disabled:opacity-50';

const change = ({ incidents, previous_incidents: before, days }: RecurringReport) => {
  if (!before) return `none recorded in the ${days} days before`;
  const percent = Math.round((100 * (incidents - before)) / before);
  if (!percent) return `about the same as the ${days} days before`;
  return `${percent > 0 ? 'up' : 'down'} ${Math.abs(percent)}% from ${before} in the ${days} days before`;
};

/** Issues that keep coming back, those most worth fixing first. */
const IncidentsPage: React.FC = () => {
  const [searchParams, setSearchParams] = useSearchParams();
  const [report, setReport] = useState<RecurringReport | null>(null);
  const [failed, setFailed] = useState(false);
  const [filter, setFilter] = useState<Filter>('ACTION');
  const [showImport, setShowImport] = useState(false);
  const [collecting, setCollecting] = useState(false);
  const latest = useRef(0);

  const requested = Number(searchParams.get('days'));
  const days = PERIODS.includes(requested) ? requested : DEFAULT_DAYS;

  const load = useCallback(async () => {
    const request = ++latest.current; // Ignore a slow answer for a period no longer selected
    try {
      const data = await getRecurringIncidents(days);
      if (request !== latest.current) return;
      setReport(data);
      setFailed(false);
    } catch {
      if (request !== latest.current) return;
      setReport(null);
      setFailed(true);
    }
  }, [days]);

  useEffect(() => {
    load();
  }, [load]);

  const handleCollect = async () => {
    try {
      setCollecting(true);
      const result = await collectJobFailures();
      toast.success(
        result.created ? `${result.created} failed job runs added` : 'No new failed job runs in the catalog'
      );
      await load();
    } catch {
      toast.error('Failed to collect job failures');
    } finally {
      setCollecting(false);
    }
  };

  const issues = report?.issues || [];
  const action = issues.filter((i) => needsAction(i.status));
  const withFix = issues.filter((i) => !needsAction(i.status));
  const shown = filter === 'ACTION' ? action : filter === 'FIX' ? withFix : issues;
  const filters: { key: Filter; label: string; count: number }[] = [
    { key: 'ACTION', label: 'Needs action', count: action.length },
    { key: 'FIX', label: 'Fix in place', count: withFix.length },
    { key: 'ALL', label: 'All', count: issues.length },
  ];

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-3">
        <h1 className="text-2xl font-semibold tracking-tight text-gray-900">Recurring incidents</h1>
        <div className="flex flex-wrap gap-2 sm:ml-auto">
          <select
            aria-label="Period"
            value={days}
            onChange={(e) => setSearchParams({ days: e.target.value })}
            className="h-9 rounded-lg border border-gray-300 bg-white px-3 text-sm font-medium text-gray-800"
          >
            {PERIODS.map((p) => <option key={p} value={p}>Last {p} days</option>)}
          </select>
          <button onClick={handleCollect} disabled={collecting} className={SECONDARY}>
            <FiDownload size={15} /> {collecting ? 'Collecting…' : 'Collect failed jobs'}
          </button>
          <button
            onClick={() => setShowImport(!showImport)}
            aria-expanded={showImport}
            className="flex h-9 items-center gap-2 rounded-lg bg-blue-700 px-3.5 text-sm font-medium text-white hover:bg-blue-800"
          >
            <FiUpload size={15} /> Import file
          </button>
        </div>
      </div>

      {showImport && <ImportIncidents onImported={load} onClose={() => setShowImport(false)} />}

      {failed ? (
        <div role="alert" className="rounded-lg bg-white p-12 text-center text-gray-600 shadow">
          <p className="mb-3">Could not load recurring incidents.</p>
          <button onClick={load} className={`${SECONDARY} mx-auto`}>Try again</button>
        </div>
      ) : !report ? (
        <div className="p-12 text-center text-gray-600">Loading incidents…</div>
      ) : (
        <>
          <p className="text-sm text-gray-700">
            <strong className="text-gray-900">{report.incidents} incidents</strong> in the last {report.days} days,{' '}
            {change(report)}.{' '}
            {report.incidents > 0 && (
              <>
                <strong className="text-gray-900">{report.repeat_incidents} ({report.repeat_percent}%)</strong> repeated
                an earlier one.
              </>
            )}
          </p>

          <section className="overflow-hidden rounded-lg bg-white shadow" aria-label="Recurring issues">
            <div className="flex flex-wrap items-center gap-3 border-b border-gray-200 px-4 py-3">
              <h2 className="text-[15px] font-semibold text-gray-900">Issues</h2>
              <span className="text-xs text-gray-600">Most worth fixing first, by severity and number of incidents</span>
              <div className="flex overflow-hidden rounded-lg border border-gray-300 text-[13px] lg:ml-auto" role="group" aria-label="Status">
                {filters.map((f, i) => (
                  <button
                    key={f.key}
                    onClick={() => setFilter(f.key)}
                    aria-pressed={filter === f.key}
                    className={`h-[34px] whitespace-nowrap px-3 font-medium ${i ? 'border-l border-gray-200 ' : ''}${
                      filter === f.key ? 'bg-gray-900 text-white' : 'bg-white text-gray-700 hover:bg-gray-50'
                    }`}
                  >
                    {f.label} <span className="tabular-nums opacity-75">{f.count}</span>
                  </button>
                ))}
              </div>
            </div>

            {shown.length === 0 ? (
              <p className="p-12 text-center text-gray-600">
                {report.incidents === 0
                  ? 'No incidents in this period. Import an export from your ticketing system, or collect failed jobs.'
                  : issues.length === 0
                    ? 'Nothing has repeated in this period.'
                    : 'No issues in this status.'}
              </p>
            ) : (
              // relative: keeps the sr-only header inside the scroll area on narrow screens
              <div className="relative overflow-x-auto">
                <table className="w-full text-sm">
                  <thead className="bg-gray-50 text-left text-xs font-semibold uppercase tracking-wide text-gray-600">
                    <tr>
                      <th className="px-4 py-2.5">Issue</th>
                      <th className="px-4 py-2.5">Status</th>
                      <th className="px-4 py-2.5 text-right">Incidents</th>
                      <th className="px-4 py-2.5">Worst</th>
                      <th className="px-4 py-2.5 text-right">Hours lost</th>
                      <th className="px-4 py-2.5">Last seen</th>
                      <th className="px-4 py-2.5">First suggestion</th>
                      <th className="px-4 py-2.5"><span className="sr-only">Open</span></th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-gray-100">
                    {shown.map((issue) => (
                      <tr key={issue.id} className="align-top hover:bg-gray-50">
                        <td className="min-w-[220px] max-w-[360px] px-4 py-3">
                          <Link to={`/incidents/${issue.id}`} className="break-words font-semibold text-gray-900 hover:text-blue-700">
                            {issue.title}
                          </Link>
                          <div className="break-words text-xs text-gray-600">
                            {[issue.service, issue.category].filter(Boolean).join(' · ')}
                          </div>
                        </td>
                        <td className="px-4 py-3"><IssueStatusBadge status={issue.status} /></td>
                        <td className="px-4 py-3 text-right font-semibold tabular-nums text-gray-900">{issue.count}</td>
                        <td className="px-4 py-3 text-gray-700">P{issue.worst_severity}</td>
                        <td className="px-4 py-3 text-right tabular-nums text-gray-700">{issue.hours_lost || '—'}</td>
                        <td className="whitespace-nowrap px-4 py-3 text-gray-700">{formatDay(issue.last_seen)}</td>
                        <td className="min-w-[260px] max-w-[420px] px-4 py-3 text-gray-700">{issue.suggestions[0] || '—'}</td>
                        <td className="px-4 py-3 text-right">
                          <Link
                            to={`/incidents/${issue.id}`}
                            aria-label={`Open ${issue.title}`}
                            className="inline-flex items-center gap-1 text-[13px] font-medium"
                          >
                            Details <FiChevronRight size={14} />
                          </Link>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        </>
      )}
    </div>
  );
};

export default IncidentsPage;
