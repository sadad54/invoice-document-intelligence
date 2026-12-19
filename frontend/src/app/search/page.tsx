"use client";

import { keepPreviousData, useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useState } from "react";
import { api } from "@/lib/api";
import { Badge, Card, Empty, ErrorBox, PageHeader, money } from "@/components/ui";

const EMPTY = { q: "", supplier: "", from: "", to: "", status: "", min_total: "", max_total: "", currency: "" };

export default function SearchPage() {
  const [form, setForm] = useState(EMPTY);
  const [params, setParams] = useState(EMPTY);
  const q = useQuery({ queryKey: ["search", params], queryFn: () => api.search(params), placeholderData: keepPreviousData });
  const set = (k: keyof typeof EMPTY) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) =>
    setForm((f) => ({ ...f, [k]: e.target.value }));
  const input = "w-full rounded-md border border-slate-300 px-3 py-2 text-sm focus:border-blue-500 focus:outline-none";

  return (
    <>
      <PageHeader
        title="Search"
        subtitle="Free text matches keywords and meaning (hybrid full-text + vector search); filters narrow by field."
      />
      <form
        onSubmit={(e) => {
          e.preventDefault();
          setParams(form);
        }}
      >
        <Card className="mb-6 grid grid-cols-2 gap-3 p-4 md:grid-cols-8">
          <input
            className={`${input} col-span-2 md:col-span-8`}
            placeholder='e.g. "consulting hours", "cloud hosting invoices", INV-01094'
            value={form.q}
            onChange={set("q")}
            data-testid="search-input"
          />
          <input className={`${input} md:col-span-2`} placeholder="Supplier" value={form.supplier} onChange={set("supplier")} />
          <label className="text-xs text-slate-500 md:col-span-1">
            From
            <input type="date" className={input} value={form.from} onChange={set("from")} />
          </label>
          <label className="text-xs text-slate-500 md:col-span-1">
            To
            <input type="date" className={input} value={form.to} onChange={set("to")} />
          </label>
          <input className={input} placeholder="Min total" inputMode="decimal" value={form.min_total} onChange={set("min_total")} />
          <input className={input} placeholder="Max total" inputMode="decimal" value={form.max_total} onChange={set("max_total")} />
          <input className={input} placeholder="Currency" maxLength={3} value={form.currency} onChange={set("currency")} />
          <select className={input} value={form.status} onChange={set("status")}>
            <option value="">Any status</option>
            <option value="needs_review">Needs review</option>
            <option value="ok">OK</option>
            <option value="corrected">Corrected</option>
            <option value="approved">Approved</option>
          </select>
          <div className="col-span-2 flex gap-2 md:col-span-8">
            <button className="rounded-md bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-700" type="submit">
              Search
            </button>
            <button
              type="button"
              className="rounded-md border border-slate-300 px-4 py-2 text-sm"
              onClick={() => {
                setForm(EMPTY);
                setParams(EMPTY);
              }}
            >
              Clear
            </button>
          </div>
        </Card>
      </form>
      <ErrorBox error={q.error} />
      {q.data && (
        <div className="mb-2 text-sm text-slate-500">
          {q.data.total} result{q.data.total === 1 ? "" : "s"}
        </div>
      )}
      {q.data?.results.length === 0 && <Empty>No matching invoices.</Empty>}
      <div className="space-y-2">
        {q.data?.results.map((h) => (
          <Card key={h.invoice.id} className="p-4" data-testid="search-hit">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div>
                <Link href={`/documents/${h.invoice.document_id}?invoice=${h.invoice.id}`} className="font-medium text-blue-700 hover:underline">
                  {h.invoice.invoice_number ?? "(no number)"} · {h.invoice.supplier_name ?? "(no supplier)"}
                </Link>
                <div className="text-xs text-slate-500">
                  {h.filename} · {h.invoice.invoice_date ?? "no date"} · {money(h.invoice.total, h.invoice.currency)}
                </div>
              </div>
              <div className="flex items-center gap-2 text-xs text-slate-500">
                {h.score != null && (
                  <span title="Rank in keyword / vector lists, fused with reciprocal rank fusion">
                    kw #{h.keyword_rank ?? "–"} · vec #{h.vector_rank ?? "–"}
                  </span>
                )}
                <Badge value={h.invoice.review_status} />
              </div>
            </div>
            {h.snippet && (
              <p
                className="mt-2 text-sm text-slate-600 [&_b]:bg-yellow-200 [&_b]:font-normal"
                // ts_headline wraps matches in <b>; the text itself comes from the user's own documents.
                dangerouslySetInnerHTML={{ __html: escapeExceptBold(h.snippet) }}
              />
            )}
          </Card>
        ))}
      </div>
    </>
  );
}

function escapeExceptBold(s: string) {
  return s
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/&lt;b&gt;/g, "<b>")
    .replace(/&lt;\/b&gt;/g, "</b>");
}
