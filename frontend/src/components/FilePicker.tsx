import { useId } from "react";

interface FilePickerProps {
  accept?: string;
  ariaLabel?: string;
  ariaDescribedby?: string;
  ariaInvalid?: boolean;
  label?: string;
  disabled?: boolean;
  className?: string;
  multiple?: boolean;
  directory?: boolean;
  fileName?: string | null;
  onChange: (files: File[]) => void;
}

export function FilePicker({
  accept,
  ariaLabel,
  ariaDescribedby,
  ariaInvalid,
  label = "Choose file",
  disabled = false,
  className,
  multiple = false,
  directory = false,
  fileName,
  onChange,
}: FilePickerProps) {
  const inputId = useId();
  const buttonClass =
    "inline-flex cursor-pointer items-center rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm font-medium text-slate-700 shadow-sm hover:bg-slate-50 peer-focus-visible:outline-2 peer-focus-visible:outline-sky-600 peer-focus-visible:outline-offset-1";

  return (
    <span className={`inline-flex items-center gap-2 ${className ?? ""}`}>
      <input
        id={inputId}
        type="file"
        ref={(input) => {
          // React's DOM typings do not expose the non-standard attribute,
          // but browsers implementing directory selection recognize it.
          if (input) {
            if (directory) input.setAttribute("webkitdirectory", "");
            else input.removeAttribute("webkitdirectory");
          }
        }}
        accept={accept}
        multiple={multiple}
        disabled={disabled}
        aria-label={ariaLabel ?? label}
        aria-describedby={ariaDescribedby}
        aria-invalid={ariaInvalid}
        className="sr-only peer"
        onChange={(e) => {
          const chosen = Array.from(e.target.files ?? []);
          // Reset so re-picking the same file(s) fires onChange again.
          e.target.value = "";
          onChange(chosen);
        }}
      />
      {disabled ? (
        <span className="inline-flex items-center rounded-md border border-slate-200 bg-slate-100 px-3 py-1.5 text-sm font-medium text-slate-600">
          {label}
        </span>
      ) : (
        <label htmlFor={inputId} className={buttonClass}>
          {label}
        </label>
      )}
      {fileName ? (
        <span className="max-w-56 min-w-0 break-all text-sm text-slate-600">
          {fileName}
        </span>
      ) : null}
    </span>
  );
}
