export interface ExportTriageItem {
  status: string;
  needs_reexport: boolean;
}

/** Terminal outcomes staff normally need to inspect before retrying or re-exporting. */
export function exportItemNeedsAction(item: ExportTriageItem): boolean {
  return item.status === "failed" || item.status === "uncertain" || item.needs_reexport;
}

export function filterExportItems<T extends ExportTriageItem>(
  items: T[],
  onlyNeedsAction: boolean,
): T[] {
  return onlyNeedsAction ? items.filter(exportItemNeedsAction) : items;
}
