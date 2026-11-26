import { useId } from "react";

interface FilePickerProps {
  accept?: string;
  ariaLabel?: string;
  label?: string;
  disabled?: boolean;
  className?: string;
  fileName?: string | null;
  onChange: (file: File | null) => void;
}

export function FilePicker({
  accept,
  ariaLabel,
  label = "Choose file",
  disabled = false,
  className,
  fileName,
  onChange,
}: FilePickerProps) {
  const inputId = useId();
  const buttonClass =
    "inline-flex cursor-pointer items-center rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm font-medium text-slate-700 shadow-sm hover:bg-slate-50 peer-focus-visible:ring-2 peer-focus-visible:ring-sky-500 peer-focus-visible:ring-offset-1";

  return (
    <span className={`inline-flex items-center gap-2 ${className ?? ""}`}>
      <input
        id={inputId}
        type="file"
        accept={accept}
        disabled={disabled}
        aria-label={ariaLabel ?? label}
        className="sr-only peer"
        onChange={(e) => onChange(e.target.files?.[0] ?? null)}
      />
      {disabled ? (
        <span className="inline-flex items-center rounded-md border border-slate-200 bg-slate-100 px-3 py-1.5 text-sm font-medium text-slate-400">
          {label}
        </span>
      ) : (
        <label htmlFor={inputId} className={buttonClass}>
          {label}
        </label>
      )}
      {fileName ? (
        <span className="max-w-56 truncate text-sm text-slate-600" title={fileName}>
          {fileName}
        </span>
      ) : null}
    </span>
  );
}
