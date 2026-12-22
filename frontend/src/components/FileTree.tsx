import type { ReactNode } from "react";

export interface FileTreeItem {
  path: string;
  selected?: boolean;
  /** Extra content shown after the basename (e.g. size or "(binary)"). */
  label?: ReactNode;
  /** Optional content rendered under the file row (e.g. expanded preview). */
  children?: ReactNode;
}

interface DirNode {
  name: string;
  dirs: Map<string, DirNode>;
  items: FileTreeItem[];
}

function basename(path: string): string {
  return path.slice(path.lastIndexOf("/") + 1);
}

function buildTree(items: FileTreeItem[]): DirNode {
  const root: DirNode = { name: "", dirs: new Map(), items: [] };
  for (const item of items) {
    const parts = item.path.split("/").filter((p) => p !== "");
    let node = root;
    for (const part of parts.slice(0, -1)) {
      let next = node.dirs.get(part);
      if (!next) {
        next = { name: part, dirs: new Map(), items: [] };
        node.dirs.set(part, next);
      }
      node = next;
    }
    node.items.push(item);
  }
  return root;
}

function DirListing({
  dir,
  onSelect,
}: {
  dir: DirNode;
  onSelect?: (path: string) => void;
}) {
  const dirs = [...dir.dirs.values()].sort((a, b) => a.name.localeCompare(b.name));
  const items = [...dir.items].sort((a, b) => a.path.localeCompare(b.path));
  return (
    <ul className="space-y-0.5">
      {dirs.map((sub) => (
        <li key={sub.name}>
          <div className="px-2 py-0.5 font-mono text-xs text-slate-600">{sub.name}/</div>
          <div className="ml-3 border-l border-slate-200 pl-1">
            <DirListing dir={sub} onSelect={onSelect} />
          </div>
        </li>
      ))}
      {items.map((item) => (
        <li key={item.path}>
          {onSelect ? (
            <button
              type="button"
              onClick={() => onSelect(item.path)}
              title={item.path}
              aria-current={item.selected || undefined}
              className={`flex w-full items-baseline gap-2 rounded px-2 py-1 text-left font-mono text-xs hover:bg-slate-100 ${
                item.selected ? "bg-sky-100 text-sky-900" : "text-slate-700"
              }`}
            >
              <span className="sr-only">{item.path}</span>
              <span aria-hidden="true" className="truncate">
                {basename(item.path)}
              </span>
              {item.label ? (
                <span className="ml-auto shrink-0 text-slate-600">{item.label}</span>
              ) : null}
            </button>
          ) : (
            <div className="px-2 py-1 font-mono text-xs text-slate-700" title={item.path}>
              <span aria-hidden="true">{basename(item.path)}</span>
              <span className="sr-only">{item.path}</span>
              {item.label ? (
                <span className="ml-2 text-slate-600">{item.label}</span>
              ) : null}
            </div>
          )}
          {item.children ? <div className="ml-4 mt-1">{item.children}</div> : null}
        </li>
      ))}
    </ul>
  );
}

/** Hierarchical file list for archive member paths (POSIX `/`-separated). */
export function FileTree({
  items,
  onSelect,
  className,
}: {
  items: FileTreeItem[];
  onSelect?: (path: string) => void;
  className?: string;
}) {
  return (
    <div className={className}>
      <DirListing dir={buildTree(items)} onSelect={onSelect} />
    </div>
  );
}
