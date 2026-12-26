import React, { useState } from 'react';
import toast from 'react-hot-toast';
import { importIncidentFile } from '../services/api';

const DATE_FORMATS = [
  { value: '', label: '2026-01-31 14:05 (ISO)' },
  { value: '%d/%m/%Y %H:%M', label: '31/01/2026 14:05' },
  { value: '%m/%d/%Y %H:%M', label: '01/31/2026 14:05' },
  { value: '%d/%m/%Y %H:%M:%S', label: '31/01/2026 14:05:00' },
  { value: '%m/%d/%Y %H:%M:%S', label: '01/31/2026 14:05:00' },
  { value: '%d/%m/%Y', label: '31/01/2026' },
  { value: '%m/%d/%Y', label: '01/31/2026' },
];
const MAX_ERRORS_SHOWN = 10;
const FIELD = 'mt-1 block h-9 w-full rounded-lg border border-gray-300 bg-white px-3 text-sm text-gray-900';

interface ImportIncidentsProps {
  onImported: () => void;
  onClose: () => void;
}

/** Import a CSV or JSON export from a ticketing or alerting system. */
const ImportIncidents: React.FC<ImportIncidentsProps> = ({ onImported, onClose }) => {
  const [file, setFile] = useState<File | null>(null);
  const [source, setSource] = useState('import');
  const [dateFormat, setDateFormat] = useState('');
  const [importing, setImporting] = useState(false);
  const [errors, setErrors] = useState<string[]>([]);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!file) return;
    try {
      setImporting(true);
      setErrors([]);
      const result = await importIncidentFile(file, source.trim(), dateFormat);
      const stored = result.created + result.updated;
      if (stored) {
        toast.success(`Incidents added: ${result.created}, updated: ${result.updated}`);
        onImported();
      } else if (!result.errors.length) {
        toast.error('The file has no incidents');
      }
      // Stay open while there are skipped rows to read.
      if (result.errors.length) setErrors(result.errors);
      else if (stored) onClose();
    } catch (error: any) {
      const detail = error?.response?.data?.detail;
      toast.error(typeof detail === 'string' ? detail : 'Import failed', { duration: 10000 });
    } finally {
      setImporting(false);
    }
  };

  return (
    <form onSubmit={submit} className="space-y-3 rounded-lg bg-white p-4 shadow" aria-label="Import incidents">
      <div className="grid gap-4 text-xs text-gray-600 md:grid-cols-3">
        <label>
          CSV or JSON file
          <input
            type="file"
            accept=".csv,.json"
            required
            onChange={(e) => setFile(e.target.files?.[0] || null)}
            className="mt-1 block w-full text-sm text-gray-900 file:mr-3 file:h-9 file:rounded-lg file:border file:border-solid file:border-gray-300 file:bg-white file:px-3 file:text-sm file:font-medium"
          />
        </label>
        <label>
          Source system
          <input
            value={source}
            onChange={(e) => setSource(e.target.value)}
            required
            pattern=".*\S.*"
            maxLength={100}
            className={FIELD}
          />
          <span className="mt-1 block">Use the same name each time, so incidents are updated, not duplicated.</span>
        </label>
        <label>
          Dates look like
          <select value={dateFormat} onChange={(e) => setDateFormat(e.target.value)} className={FIELD}>
            {DATE_FORMATS.map((f) => (
              <option key={f.value} value={f.value}>{f.label}</option>
            ))}
          </select>
          <span className="mt-1 block">Times without a time zone are read as UTC.</span>
        </label>
      </div>

      {errors.length > 0 && (
        <div role="alert" className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">
          <p className="font-semibold">{errors.length} {errors.length === 1 ? 'row was' : 'rows were'} skipped</p>
          <ul className="mt-1 list-disc break-words pl-5">
            {errors.slice(0, MAX_ERRORS_SHOWN).map((e) => <li key={e}>{e}</li>)}
          </ul>
          {errors.length > MAX_ERRORS_SHOWN && <p className="mt-1">and {errors.length - MAX_ERRORS_SHOWN} more</p>}
        </div>
      )}

      <div className="flex gap-2">
        <button
          type="submit"
          disabled={importing || !file}
          className="h-9 rounded-lg bg-blue-700 px-3.5 text-sm font-medium text-white hover:bg-blue-800 disabled:opacity-50"
        >
          {importing ? 'Importing…' : 'Import'}
        </button>
        <button
          type="button"
          onClick={onClose}
          className="h-9 rounded-lg border border-gray-300 bg-white px-3.5 text-sm font-medium text-gray-800 hover:bg-gray-50"
        >
          Close
        </button>
      </div>
    </form>
  );
};

export default ImportIncidents;
