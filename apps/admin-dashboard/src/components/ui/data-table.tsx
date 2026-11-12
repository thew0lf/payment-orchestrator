"use client";

import { flexRender, getCoreRowModel, useReactTable, type ColumnDef } from "@tanstack/react-table";

import { cn } from "@/lib/utils";

export function DataTable<T>({ columns, data, onRowClick, empty = "Nothing here yet." }: { columns: ColumnDef<T, unknown>[]; data: T[]; onRowClick?: (row: T) => void; empty?: string }) {
  const table = useReactTable({ data, columns, getCoreRowModel: getCoreRowModel() });
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-sm">
        <thead>
          {table.getHeaderGroups().map((hg) => (
            <tr key={hg.id} className="border-b border-line text-left text-xs uppercase tracking-wide text-muted">
              {hg.headers.map((h) => (
                <th key={h.id} className="px-4 py-2 font-medium">{flexRender(h.column.columnDef.header, h.getContext())}</th>
              ))}
            </tr>
          ))}
        </thead>
        <tbody>
          {table.getRowModel().rows.length === 0 ? (
            <tr><td className="px-4 py-8 text-center text-muted" colSpan={columns.length}>{empty}</td></tr>
          ) : (
            table.getRowModel().rows.map((row) => (
              <tr key={row.id} onClick={onRowClick ? () => onRowClick(row.original) : undefined} className={cn("border-b border-line/70 last:border-0", onRowClick && "cursor-pointer hover:bg-wash/60")}>
                {row.getVisibleCells().map((cell) => (
                  <td key={cell.id} className="px-4 py-2.5 align-middle">{flexRender(cell.column.columnDef.cell, cell.getContext())}</td>
                ))}
              </tr>
            ))
          )}
        </tbody>
      </table>
    </div>
  );
}
