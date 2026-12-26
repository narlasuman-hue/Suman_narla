import React, { useCallback, useEffect, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { FiAlertCircle, FiArrowLeft } from 'react-icons/fi';
import { format } from 'date-fns';
import toast from 'react-hot-toast';
import { getRecurringIssue, recordIssueFix, RecurringIssueDetail } from '../services/api';
import { LoadingSpinner } from '../components/LoadingSpinner';
import { formatDay, formatDayTime, ISSUE_STATUS, IssueStatusBadge } from '../components/issueBadges';

const FIELD = 'mt-1 block w-full rounded-lg border border-gray-300 bg-white px-3 text-sm text-gray-900';

const FixForm: React.FC<{ issueId: number; onSaved: (issue: RecurringIssueDetail) => void }> = ({ issueId, onSaved }) => {
  const [description, setDescription] = useState('');
  const [appliedAt, setAppliedAt] = useState('');
  const [saving, setSaving] = useState(false);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!description.trim()) return;
    try {
      setSaving(true);
      onSaved(
        await recordIssueFix(issueId, description.trim(), appliedAt ? new Date(appliedAt).toISOString() : undefined)
      );
      setDescription('');
      setAppliedAt('');
      toast.success('Fix recorded');
    } catch {
      toast.error('Failed to record the fix');
    } finally {
      setSaving(false);
    }
  };

  return (
    <form onSubmit={submit} className="space-y-3 text-xs text-gray-600">
      <label className="block">
        What was changed
        <textarea
          value={description}
          onChange={(e) => setDescription(e.target.value)}
          required
          rows={2}
          className={`${FIELD} py-2`}
        />
      </label>
      <label className="block">
        Applied at (your time; leave empty for now)
        <input
          type="datetime-local"
          value={appliedAt}
          max={format(new Date(), "yyyy-MM-dd'T'HH:mm")}
          onChange={(e) => setAppliedAt(e.target.value)}
          className={`${FIELD} h-9`}
        />
      </label>
      <button
        type="submit"
        disabled={saving || !description.trim()}
        className="h-9 rounded-lg bg-blue-700 px-3.5 text-sm font-medium text-white hover:bg-blue-800 disabled:opacity-50"
      >
        {saving ? 'Saving…' : 'Record fix'}
      </button>
    </form>
  );
};

/** One recurring issue: how to stop it, the fixes tried, and every incident. */
const IncidentIssueDetail: React.FC = () => {
  const { id } = useParams<{ id: string }>();
  const [issue, setIssue] = useState<RecurringIssueDetail | null>(null);
  const [problem, setProblem] = useState<string | null>(null);

  const load = useCallback(async () => {
    setIssue(null);
    setProblem(null);
    try {
      setIssue(await getRecurringIssue(Number(id)));
    } catch (error: any) {
      const missing = [404, 422].includes(error?.response?.status);
      setProblem(missing ? 'Issue not found' : 'Could not load this issue');
    }
  }, [id]);

  useEffect(() => {
    load();
  }, [load]);

  const backLink = (
    <Link to="/incidents" className="inline-flex items-center gap-1 text-sm text-gray-600 hover:text-gray-900">
      <FiArrowLeft size={15} /> Recurring incidents
    </Link>
  );

  if (problem) {
    return (
      <div className="space-y-4">
        {backLink}
        <div className="rounded-lg bg-white p-12 text-center shadow">
          <FiAlertCircle className="mx-auto mb-3 text-gray-400" size={36} />
          <p className="text-gray-600">{problem}</p>
        </div>
      </div>
    );
  }
  if (!issue) return <LoadingSpinner />;

  const facts: [string, React.ReactNode][] = [
    ['Service', issue.service],
    ['Type', issue.category || '—'],
    ['Incidents', issue.count],
    ['Worst severity', `P${issue.worst_severity}`],
    ['Hours lost', issue.hours_lost || '—'],
    ['First seen', formatDay(issue.first_seen)],
    ['Last seen', formatDay(issue.last_seen)],
  ];

  return (
    <div className="space-y-4">
      {backLink}
      <div>
        <div className="flex flex-wrap items-center gap-2.5">
          <h1 className="min-w-0 break-words text-2xl font-semibold tracking-tight text-gray-900">{issue.title}</h1>
          <IssueStatusBadge status={issue.status} />
        </div>
        <p className="mt-1 text-sm text-gray-600">{ISSUE_STATUS[issue.status].meaning}</p>
      </div>

      <section className="rounded-lg bg-white p-4 shadow" aria-label="Issue details">
        <dl className="grid gap-x-6 gap-y-3 text-sm" style={{ gridTemplateColumns: 'repeat(auto-fit, minmax(130px, 1fr))' }}>
          {facts.map(([label, value]) => (
            <div key={label}>
              <dt className="text-xs text-gray-600">{label}</dt>
              <dd className="mt-0.5 break-words text-gray-900">{value}</dd>
            </div>
          ))}
        </dl>
      </section>

      <div className="grid items-start gap-4 lg:grid-cols-3">
        <section className="rounded-lg bg-white p-4 shadow lg:col-span-2" aria-label="Suggestions">
          <h2 className="mb-3 text-[15px] font-semibold text-gray-900">How to stop it</h2>
          {issue.suggestions.length ? (
            <ol className="list-decimal space-y-2.5 break-words pl-5 text-sm text-gray-800">
              {issue.suggestions.map((s) => <li key={s}>{s}</li>)}
            </ol>
          ) : (
            <p className="text-sm text-gray-600">Nothing to do while the fix is holding.</p>
          )}
        </section>

        <section className="space-y-4 rounded-lg bg-white p-4 shadow" aria-label="Fixes">
          <h2 className="text-[15px] font-semibold text-gray-900">Fixes</h2>
          {issue.fixes.length > 0 && (
            <ul className="space-y-2 text-sm">
              {issue.fixes.map((f, i) => (
                <li key={i}>
                  <div className="text-xs text-gray-600">{formatDayTime(f.applied_at)}</div>
                  <div className="break-words text-gray-900">{f.description}</div>
                </li>
              ))}
            </ul>
          )}
          <FixForm key={issue.id} issueId={issue.id} onSaved={setIssue} />
        </section>
      </div>

      <section className="overflow-hidden rounded-lg bg-white shadow" aria-label="Incidents">
        <h2 className="border-b border-gray-200 px-4 py-3 text-[15px] font-semibold text-gray-900">Incidents</h2>
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="bg-gray-50 text-left text-xs font-semibold uppercase tracking-wide text-gray-600">
              <tr>
                <th className="px-4 py-2.5">Opened</th>
                <th className="px-4 py-2.5">Incident</th>
                <th className="px-4 py-2.5">Severity</th>
                <th className="px-4 py-2.5">Root cause</th>
                <th className="px-4 py-2.5">Resolution</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-gray-100">
              {[...issue.incidents].reverse().map((i) => (
                <tr key={`${i.source}-${i.external_id}`} className="align-top">
                  <td className="whitespace-nowrap px-4 py-3 text-gray-700">{formatDayTime(i.opened_at)}</td>
                  <td className="min-w-[220px] px-4 py-3">
                    <div className="break-words text-gray-900">{i.title}</div>
                    <div className="break-all text-xs text-gray-600">{i.external_id} · {i.source}</div>
                  </td>
                  <td className="px-4 py-3 text-gray-700">P{i.severity}</td>
                  <td className="px-4 py-3 text-gray-700">{i.root_cause || '—'}</td>
                  <td className="px-4 py-3 text-gray-700">{i.resolution || '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
};

export default IncidentIssueDetail;
