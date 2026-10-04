import type { HistoryEntry } from '../../types/api';

interface HistorySidebarProps {
  history: HistoryEntry[];
  loading: boolean;
  selectedId?: number | null;
  onSelect: (id: number) => void;
}

function formatDate(iso: string): string {
  try {
    const d = new Date(iso);
    return d.toLocaleDateString('en-GB', { day: '2-digit', month: 'short' })
      + ' · ' + d.toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' });
  } catch {
    return iso;
  }
}

export function HistorySidebar({ history, loading, selectedId, onSelect }: HistorySidebarProps) {
  return (
    <aside className="w-full lg:w-72 flex-shrink-0 bg-white border-r border-border px-5 py-6 overflow-y-auto">
      <div className="eyebrow text-muted mb-4">My submissions</div>

      {loading && (
        <div className="text-[13px] text-muted">Loading…</div>
      )}

      {!loading && history.length === 0 && (
        <div className="text-[13px] text-muted leading-relaxed">
          No submissions yet. Analyse a file to start building your history.
        </div>
      )}

      {!loading && history.map((entry, i) => {
        const isExam = entry.submission_type === 'exam';

        const previous = history
          .slice(i + 1)
          .find((h) => h.filename === entry.filename && h.submission_type === entry.submission_type);

        let trendLabel: string | null = null;
        let trendClass = '';
        if (previous) {
          // Review: lower quality_score is better. Exam: higher grade is better.
          const improved = isExam
            ? entry.quality_score > previous.quality_score
            : entry.quality_score < previous.quality_score;
          const regressed = isExam
            ? entry.quality_score < previous.quality_score
            : entry.quality_score > previous.quality_score;

          if (improved) { trendLabel = isExam ? '↑ improved' : '↓ improved'; trendClass = 'text-ok'; }
          else if (regressed) { trendLabel = isExam ? '↓ regressed' : '↑ regressed'; trendClass = 'text-esprit-red'; }
          else { trendLabel = '= unchanged'; trendClass = 'text-muted'; }
        }

        const isSelected = entry.id === selectedId;

        return (
          <div
            key={entry.id}
            onClick={() => onSelect(entry.id)}
            role="button"
            tabIndex={0}
            onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') onSelect(entry.id); }}
            className={`border-b border-border py-3 last:border-0 cursor-pointer rounded-md px-2 -mx-2 transition-colors
              ${isSelected ? 'bg-esprit-red/5' : 'hover:bg-black/[0.02]'}`}
          >
            <div className="flex items-center gap-1.5">
              <span
                className={`text-[9.5px] font-semibold uppercase tracking-wide px-1.5 py-0.5 rounded shrink-0
                  ${isExam ? 'bg-esprit-red/10 text-esprit-red' : 'bg-black/5 text-esprit-grey-light'}`}
              >
                {isExam ? 'Exam' : 'Review'}
              </span>
              <div className="font-mono text-[12.5px] text-ink truncate font-medium">{entry.filename}</div>
            </div>
            <div className="text-[11px] text-muted mt-1">{formatDate(entry.timestamp)}</div>
            <div className="flex items-center gap-3 mt-1.5 text-[11.5px]">
              {isExam ? (
                <span className="text-esprit-grey-light">grade {entry.quality_score}/20</span>
              ) : (
                <>
                  <span className="text-esprit-grey-light">
                    {entry.total_issues} issue{entry.total_issues !== 1 ? 's' : ''}
                  </span>
                  <span className="text-muted">score {entry.quality_score}</span>
                </>
              )}
              {trendLabel && <span className={trendClass}>{trendLabel}</span>}
            </div>
          </div>
        );
      })}
    </aside>
  );
}