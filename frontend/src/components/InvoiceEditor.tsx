"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { FIELD_LABELS, api, type Invoice, type VError } from "@/lib/api";
import { Badge, ErrorBox, confidenceColor } from "./ui";

type Line = { description: string; quantity: string; unit_price: string; amount: string };

const toLines = (inv: Invoice): Line[] =>
  inv.line_items.map((l) => ({
    description: l.description ?? "",
    quantity: l.quantity != null ? String(Number(l.quantity)) : "",
    unit_price: l.unit_price != null ? String(Number(l.unit_price)) : "",
    amount: l.amount ?? "",
  }));

/**
 * Right side of the detail page: every extracted field with its confidence and validation errors next to
 * it; clicking a field shows its evidence on the left. Saving re-validates on the server and logs an audit entry.
 */
export default function InvoiceEditor({
  inv,
  onEvidence,
  activeField,
}: {
  inv: Invoice;
  onEvidence: (field: string, text: string | null, page: number | null) => void;
  activeField: string | null;
}) {
  const qc = useQueryClient();
  // Parent remounts this component (key) whenever the saved invoice changes, so state starts fresh.
  const [values, setValues] = useState<Record<string, string>>(() =>
    Object.fromEntries(Object.keys(FIELD_LABELS).map((k) => [k, inv.fields[k]?.value ?? ""])),
  );
  const [lines, setLines] = useState<Line[]>(() => toLines(inv));
  const [user, setUser] = useState("reviewer");
  const [showLog, setShowLog] = useState(false);

  const byField = useMemo(() => {
    const m: Record<string, VError[]> = {};
    for (const e of inv.validation_errors) (m[e.field?.startsWith("line_items") ? "line_items" : e.field ?? "_"] ??= []).push(e);
    return m;
  }, [inv.validation_errors]);

  const changedFields = Object.fromEntries(
    Object.entries(values)
      .filter(([k, v]) => (inv.fields[k]?.value ?? "") !== v)
      .map(([k, v]) => [k, v.trim() === "" ? null : v]),
  );
  const linesChanged = JSON.stringify(lines) !== JSON.stringify(toLines(inv));
  const dirty = Object.keys(changedFields).length > 0 || linesChanged;

  const save = useMutation({
    mutationFn: (approve: boolean) =>
      api.patchInvoice(inv.id, {
        fields: changedFields,
        line_items: linesChanged
          ? lines.map((l) => ({
              description: l.description || null,
              quantity: l.quantity || null,
              unit_price: l.unit_price || null,
              amount: l.amount || null,
            }))
          : undefined,
        approve,
        user,
      }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["results", inv.document_id] });
      qc.invalidateQueries({ queryKey: ["status", inv.document_id] });
      qc.invalidateQueries({ queryKey: ["review"] });
      qc.invalidateQueries({ queryKey: ["documents"] });
    },
  });

  const cell = "w-full rounded border border-transparent bg-transparent px-1.5 py-1 text-sm hover:border-slate-300 focus:border-blue-500 focus:bg-white focus:outline-none";

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Badge value={inv.review_status} />
          <span className="text-xs text-slate-500">
            {inv.sheet_name ? `Sheet ${inv.sheet_name}` : `Pages ${inv.page_start}–${inv.page_end}`} · extracted by{" "}
            {String(inv.extraction_meta.provider ?? "?")}
          </span>
        </div>
        {(byField._ ?? []).map((e) => (
          <div key={e.id} className="w-full text-xs">
            <Badge value={e.severity} /> <span className="text-slate-700">{e.message}</span>
          </div>
        ))}
      </div>

      <table className="w-full text-sm">
        <tbody className="divide-y divide-slate-100">
          {Object.entries(FIELD_LABELS).map(([k, label]) => {
            const f = inv.fields[k];
            const errs = byField[k] ?? [];
            const active = activeField === k;
            return (
              <tr
                key={k}
                className={`cursor-pointer align-top ${active ? "bg-yellow-50" : "hover:bg-slate-50"}`}
                onClick={() => onEvidence(k, f?.evidence?.text ?? null, f?.evidence?.page ?? null)}
                data-testid={`field-${k}`}
              >
                <td className="w-32 py-1.5 pr-2 text-xs font-medium text-slate-500">{label}</td>
                <td className="py-1">
                  <input
                    className={cell}
                    value={values[k] ?? ""}
                    placeholder="—"
                    onChange={(e) => setValues((v) => ({ ...v, [k]: e.target.value }))}
                    aria-label={label}
                    data-testid={`input-${k}`}
                  />
                  {f?.normalized && f.normalized !== f.value && <div className="px-1.5 text-xs text-slate-400">→ {f.normalized}</div>}
                  {f && !f.grounded && (
                    <div className="px-1.5 text-xs text-red-700">Model value discarded: not found in the document</div>
                  )}
                  {errs.map((e) => (
                    <div key={e.id} className={`px-1.5 text-xs ${e.severity === "error" ? "text-red-700" : e.severity === "warning" ? "text-amber-700" : "text-sky-700"}`}>
                      {e.message}
                    </div>
                  ))}
                </td>
                <td className={`w-20 py-1.5 text-right text-xs tabular-nums ${confidenceColor(f?.value ? f.confidence : null)}`}>
                  {f?.corrected ? "edited" : f?.confirmed ? "confirmed" : f?.value ? f.confidence.toFixed(2) : ""}
                  {f?.evidence?.page && <div className="text-slate-400">p.{f.evidence.page}</div>}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>

      <div>
        <div className="mb-1 flex items-center justify-between">
          <h3 className="text-sm font-semibold">Line items</h3>
          <button
            className="text-xs text-blue-700 hover:underline"
            onClick={() => setLines((ls) => [...ls, { description: "", quantity: "", unit_price: "", amount: "" }])}
          >
            + add line
          </button>
        </div>
        {(byField.line_items ?? []).map((e) => (
          <div key={e.id} className="text-xs text-red-700">
            {e.message}
          </div>
        ))}
        <table className="w-full text-sm">
          <thead className="text-left text-xs text-slate-500">
            <tr>
              <th className="py-1">Description</th>
              <th className="w-16 py-1">Qty</th>
              <th className="w-24 py-1">Unit price</th>
              <th className="w-24 py-1">Amount</th>
              <th className="w-6" />
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {lines.map((l, i) => {
              const li = inv.line_items[i];
              return (
                <tr
                  key={i}
                  className="cursor-pointer hover:bg-slate-50"
                  onClick={() => li && onEvidence(`line-${i}`, li.evidence?.text ?? null, li.evidence?.page ?? null)}
                >
                  {(["description", "quantity", "unit_price", "amount"] as const).map((c) => (
                    <td key={c} className="py-0.5">
                      <input
                        className={cell}
                        value={l[c]}
                        onChange={(e) => setLines((ls) => ls.map((x, j) => (j === i ? { ...x, [c]: e.target.value } : x)))}
                      />
                    </td>
                  ))}
                  <td>
                    <button
                      className="px-1 text-slate-400 hover:text-red-600"
                      title="Remove line"
                      onClick={(e) => {
                        e.stopPropagation();
                        setLines((ls) => ls.filter((_, j) => j !== i));
                      }}
                    >
                      ×
                    </button>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
        {lines.length === 0 && <div className="py-2 text-xs text-slate-400">No line items extracted.</div>}
      </div>

      <div className="flex flex-wrap items-center gap-2 border-t border-slate-200 pt-4">
        <input
          className="w-36 rounded-md border border-slate-300 px-2 py-1.5 text-sm"
          value={user}
          onChange={(e) => setUser(e.target.value)}
          aria-label="Reviewer name"
          title="Recorded in the audit trail"
        />
        <button
          className="rounded-md bg-slate-900 px-4 py-1.5 text-sm font-medium text-white hover:bg-slate-700 disabled:opacity-40"
          disabled={!dirty || save.isPending}
          onClick={() => save.mutate(false)}
          data-testid="save"
        >
          {save.isPending ? "Saving…" : "Save & re-validate"}
        </button>
        <button
          className="rounded-md border border-emerald-600 px-4 py-1.5 text-sm font-medium text-emerald-700 hover:bg-emerald-50 disabled:opacity-40"
          disabled={save.isPending || inv.review_status === "approved"}
          onClick={() => save.mutate(true)}
          data-testid="approve"
        >
          {dirty ? "Save & approve" : "Approve"}
        </button>
        {dirty && (
          <button className="text-xs text-slate-500 hover:underline" onClick={() => {
            setValues(Object.fromEntries(Object.keys(FIELD_LABELS).map((k) => [k, inv.fields[k]?.value ?? ""])));
            setLines(toLines(inv));
          }}>
            Discard changes
          </button>
        )}
      </div>
      <ErrorBox error={save.error} />

      <div>
        <button className="text-xs text-slate-500 hover:underline" onClick={() => setShowLog((v) => !v)}>
          {showLog ? "Hide" : "Show"} audit trail ({inv.corrections.length})
        </button>
        {showLog && (
          <ul className="mt-2 space-y-1 text-xs text-slate-600">
            {inv.corrections.length === 0 && <li>No changes yet.</li>}
            {inv.corrections.map((c) => (
              <li key={c.id}>
                <span className="text-slate-400">{new Date(c.created_at).toLocaleString()}</span> · {c.user} · <b>{c.field}</b>:{" "}
                {JSON.stringify(c.old_value?.value ?? c.old_value)} → {JSON.stringify(c.new_value?.value ?? c.new_value)}
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}
