"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { api } from "@/lib/api";
import { Badge, Card, Empty, ErrorBox, PageHeader, confidenceColor, money } from "@/components/ui";

export default function ReviewPage() {
  const q = useQuery({ queryKey: ["review"], queryFn: api.reviewQueue, refetchInterval: 5000 });
  return (
    <>
      <PageHeader
        title="Review queue"
        subtitle="Records with a failed rule or a low-confidence field. Lowest confidence first."
      />
      <ErrorBox error={q.error} />
      {q.data?.length === 0 && <Empty>Nothing to review.</Empty>}
      <div className="space-y-3">
        {q.data?.map(({ invoice: inv, filename, errors }) => (
          <Card key={inv.id} className="p-4">
            <div className="flex flex-wrap items-start justify-between gap-4">
              <div>
                <Link
                  href={`/documents/${inv.document_id}?invoice=${inv.id}`}
                  className="font-medium text-blue-700 hover:underline"
                >
                  {inv.invoice_number ?? "(no invoice number)"} · {inv.supplier_name ?? "(no supplier)"}
                </Link>
                <div className="mt-0.5 text-xs text-slate-500">
                  {filename} · {inv.sheet_name ? `sheet ${inv.sheet_name}` : `pages ${inv.page_start}–${inv.page_end}`} ·{" "}
                  {inv.invoice_date ?? "no date"} · {money(inv.total, inv.currency)}
                </div>
              </div>
              <div className="text-right text-xs">
                <div className={confidenceColor(inv.min_confidence)}>
                  min confidence {inv.min_confidence != null ? inv.min_confidence.toFixed(2) : "—"}
                </div>
              </div>
            </div>
            <ul className="mt-3 space-y-1">
              {errors.map((e) => (
                <li key={e.id} className="flex items-start gap-2 text-sm">
                  <Badge value={e.severity} />
                  <span className="text-slate-700">{e.message}</span>
                </li>
              ))}
            </ul>
          </Card>
        ))}
      </div>
    </>
  );
}
