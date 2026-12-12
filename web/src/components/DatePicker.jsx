import { Calendar, ChevronLeft, ChevronRight, X } from 'lucide-react';
import { useEffect, useMemo, useRef, useState } from 'react';
import { formatDateBR } from '../utils/format';

const WEEKDAYS = [
  { key: 'dom', label: 'D' },
  { key: 'seg', label: 'S' },
  { key: 'ter', label: 'T' },
  { key: 'qua', label: 'Q' },
  { key: 'qui', label: 'Q' },
  { key: 'sex', label: 'S' },
  { key: 'sab', label: 'S' },
];
const MONTHS = [
  'Janeiro',
  'Fevereiro',
  'Março',
  'Abril',
  'Maio',
  'Junho',
  'Julho',
  'Agosto',
  'Setembro',
  'Outubro',
  'Novembro',
  'Dezembro',
];

function parseIso(iso) {
  if (!iso || !/^\d{4}-\d{2}-\d{2}$/.test(iso)) return null;
  const [y, m, d] = iso.split('-').map(Number);
  return { year: y, month: m - 1, day: d };
}

function toIso(year, month, day) {
  const mm = String(month + 1).padStart(2, '0');
  const dd = String(day).padStart(2, '0');
  return `${year}-${mm}-${dd}`;
}

function buildCalendarCells(year, month) {
  const firstDow = new Date(year, month, 1).getDay();
  const daysInMonth = new Date(year, month + 1, 0).getDate();
  const cells = [];
  for (let i = 0; i < firstDow; i += 1) {
    cells.push({ key: `pad-${year}-${month}-${i}`, iso: null });
  }
  for (let day = 1; day <= daysInMonth; day += 1) {
    const iso = toIso(year, month, day);
    cells.push({ key: iso, iso });
  }
  return cells;
}

export default function DatePicker({
  id,
  value,
  onChange,
  min = '1995-01-01',
  max,
  placeholder = 'DD/MM/AAAA',
  allowClear = false,
  ariaLabel,
  style,
}) {
  const todayIso = useMemo(() => new Date().toISOString().slice(0, 10), []);
  const effectiveMax = max || todayIso;
  const parsed = parseIso(value);
  const todayParsed = parseIso(todayIso);

  const [open, setOpen] = useState(false);
  const [popoverPos, setPopoverPos] = useState({ top: 0, left: 0 });
  const [viewYear, setViewYear] = useState(parsed?.year ?? todayParsed.year);
  const [viewMonth, setViewMonth] = useState(parsed?.month ?? todayParsed.month);
  const wrapRef = useRef(null);
  const triggerRef = useRef(null);

  const toggleOpen = () => {
    if (!open && triggerRef.current) {
      const rect = triggerRef.current.getBoundingClientRect();
      const popWidth = 280;
      const popHeight = 330;
      const spaceBelow = window.innerHeight - rect.bottom;
      const top =
        spaceBelow >= popHeight || spaceBelow >= rect.top
          ? rect.bottom + 6
          : Math.max(8, rect.top - popHeight - 6);
      const left = Math.min(Math.max(8, rect.left), window.innerWidth - popWidth - 8);
      setPopoverPos({ top, left });
    }
    setOpen((v) => !v);
  };

  useEffect(() => {
    const next = parseIso(value);
    if (next) {
      setViewYear(next.year);
      setViewMonth(next.month);
    }
  }, [value]);

  useEffect(() => {
    if (!open) return undefined;
    const onMouseDown = (ev) => {
      if (wrapRef.current && !wrapRef.current.contains(ev.target)) {
        setOpen(false);
      }
    };
    const onKeyDown = (ev) => {
      if (ev.key === 'Escape') setOpen(false);
    };
    document.addEventListener('mousedown', onMouseDown);
    document.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('mousedown', onMouseDown);
      document.removeEventListener('keydown', onKeyDown);
    };
  }, [open]);

  const minYear = parseIso(min)?.year ?? 1995;
  const maxYear = parseIso(effectiveMax)?.year ?? todayParsed.year;
  const years = useMemo(() => {
    const list = [];
    for (let y = maxYear; y >= minYear; y -= 1) {
      list.push(y);
    }
    return list;
  }, [minYear, maxYear]);

  const cells = useMemo(() => buildCalendarCells(viewYear, viewMonth), [viewYear, viewMonth]);

  const shiftMonth = (delta) => {
    let nextMonth = viewMonth + delta;
    let nextYear = viewYear;
    if (nextMonth < 0) {
      nextMonth = 11;
      nextYear -= 1;
    } else if (nextMonth > 11) {
      nextMonth = 0;
      nextYear += 1;
    }
    if (nextYear >= minYear && nextYear <= maxYear) {
      setViewYear(nextYear);
      setViewMonth(nextMonth);
    }
  };

  const selectDate = (iso) => {
    if ((min && iso < min) || (effectiveMax && iso > effectiveMax)) return;
    onChange(iso);
    setOpen(false);
  };

  const isDisabled = (iso) => (min && iso < min) || (effectiveMax && iso > effectiveMax);

  return (
    <div ref={wrapRef} className="ww-datepicker" style={style}>
      <div className="ww-datepicker-control">
        <button
          ref={triggerRef}
          id={id}
          type="button"
          className={`input ww-datepicker-trigger ${open ? 'open' : ''} ${
            allowClear && value ? 'has-clear' : ''
          }`}
          onClick={toggleOpen}
          aria-label={ariaLabel || placeholder}
          aria-expanded={open}
        >
          <span className={`mono ${value ? '' : 'text-muted'}`}>
            {value ? formatDateBR(value) : placeholder}
          </span>
          <Calendar size={14} className="text-muted" style={{ flexShrink: 0 }} />
        </button>
        {allowClear && value && (
          <button
            type="button"
            className="ww-datepicker-clear"
            title="Limpar data"
            aria-label="Limpar data"
            onClick={() => onChange('')}
          >
            <X size={13} />
          </button>
        )}
      </div>

      {open && (
        <div
          className="ww-datepicker-popover"
          style={{ top: popoverPos.top, left: popoverPos.left }}
        >
          <div className="ww-datepicker-header">
            <button
              type="button"
              className="ww-datepicker-nav"
              onClick={() => shiftMonth(-1)}
              aria-label="Mês anterior"
            >
              <ChevronLeft size={15} />
            </button>

            <div className="ww-datepicker-selects">
              <select
                className="ww-datepicker-select"
                value={viewMonth}
                onChange={(e) => setViewMonth(Number(e.target.value))}
                aria-label="Mês"
              >
                {MONTHS.map((label, idx) => (
                  <option key={label} value={idx}>
                    {label}
                  </option>
                ))}
              </select>
              <select
                className="ww-datepicker-select mono"
                value={viewYear}
                onChange={(e) => setViewYear(Number(e.target.value))}
                aria-label="Ano"
              >
                {years.map((yr) => (
                  <option key={yr} value={yr}>
                    {yr}
                  </option>
                ))}
              </select>
            </div>

            <button
              type="button"
              className="ww-datepicker-nav"
              onClick={() => shiftMonth(1)}
              aria-label="Próximo mês"
            >
              <ChevronRight size={15} />
            </button>
          </div>

          <div className="ww-datepicker-weekdays">
            {WEEKDAYS.map((wd) => (
              <span key={wd.key}>{wd.label}</span>
            ))}
          </div>

          <div className="ww-datepicker-grid">
            {cells.map((cell) => {
              if (!cell.iso) {
                return <span key={cell.key} className="ww-datepicker-empty" />;
              }
              const dayNum = Number(cell.iso.slice(8, 10));
              const selected = cell.iso === value;
              const isToday = cell.iso === todayIso;
              const disabled = isDisabled(cell.iso);
              return (
                <button
                  key={cell.key}
                  type="button"
                  disabled={disabled}
                  className={`ww-datepicker-day ${selected ? 'selected' : ''} ${
                    isToday ? 'today' : ''
                  }`}
                  onClick={() => selectDate(cell.iso)}
                >
                  {dayNum}
                </button>
              );
            })}
          </div>

          <div className="ww-datepicker-footer">
            <button
              type="button"
              className="ww-datepicker-today-btn"
              disabled={isDisabled(todayIso)}
              onClick={() => selectDate(todayIso)}
            >
              Hoje
            </button>
            {allowClear && value && (
              <button
                type="button"
                className="ww-datepicker-today-btn"
                onClick={() => {
                  onChange('');
                  setOpen(false);
                }}
              >
                Limpar
              </button>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
