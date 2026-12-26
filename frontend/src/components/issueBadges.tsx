/** Small shared pieces for the recurring incident pages. */
import React from 'react';
import { format } from 'date-fns';
import { IssueStatus } from '../services/api';
import { parseUtc } from './lineageBadges';

export const ISSUE_STATUS: Record<IssueStatus, { label: string; style: string; meaning: string }> = {
  recurred: {
    label: 'Fix failed',
    style: 'bg-red-700 text-white',
    meaning: 'Incidents were opened after the fix',
  },
  open: { label: 'Open', style: 'bg-orange-100 text-orange-900', meaning: 'No fix recorded yet' },
  verifying: {
    label: 'Verifying',
    style: 'bg-blue-50 text-blue-800',
    meaning: 'No repeat since the fix, but too early to tell',
  },
  fixed: { label: 'Fixed', style: 'bg-green-50 text-green-800', meaning: 'Quiet long enough since the fix' },
};

export const needsAction = (status: IssueStatus) => status === 'open' || status === 'recurred';

export const IssueStatusBadge: React.FC<{ status: IssueStatus }> = ({ status }) => {
  const { label, style, meaning } = ISSUE_STATUS[status];
  return (
    <span title={meaning} className={`whitespace-nowrap rounded px-2 py-0.5 text-xs font-semibold ${style}`}>
      {label}
    </span>
  );
};

/** Incident history spans years, so these include the year. Shown in the viewer's time zone. */
export const formatDay = (iso: string) => format(parseUtc(iso)!, 'MMM d, yyyy');
export const formatDayTime = (iso: string) => format(parseUtc(iso)!, 'MMM d, yyyy HH:mm');
