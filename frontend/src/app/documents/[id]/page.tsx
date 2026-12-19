"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useParams, useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import DocumentViewer from "@/components/DocumentViewer";
import InvoiceEditor from "@/components/InvoiceEditor";
import { Badge, Card, ErrorBox, Progress, money } from "@/components/ui";
import { api } from "@/lib/api";

const DONE = new Set(["completed", "needs_review", "failed"]);

function Detail() {
  const { id } = useParams<{ id: string }>();
  const search = useSearchParams();
  const qc = useQueryClient();

  const status = useQuery({
    queryKey: ["status", id],
    queryFn: () => api.status(id),
    refetchInterval: (q) => (DONE.has(q.state.data?.document.status ?? "") ? false : 1000),
  });
  const done = DONE.has(status.data?.document.status ?? "");
  const results = useQuery({ queryKey: ["results", id], queryFn: () => api.results(id), enabled: done });
  const pages = useQuery({ queryKey: ["pages", id], queryFn: () => api.pages(id), enabled: done });

  const [selected, setSelected] = useState<string | null>(search.get("invoice"));
  const [pageOverride, setPage] = useState<number | null>(null);
  const [evidence, setEvidence] = useState<{ field: string; text: string | null } | null>(null);

  const invoices = results.data?.invoices ?? [];
  const inv = invoices.find((i) => i.id === selected) ?? invoices[0];

  // The viewer shows the selected invoice's first page until the user navigates or clicks evidence.
  const page = pageOverride ?? inv?.page_start ?? 1;
  const selectInvoice = (invId: string) => {
    setSelected(invId);
    setPage(null);
    setEvidence(null);
  };

  const retry = useMutation({
    mutationFn: (jobId: string) => api.retryJob(jobId),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["status", id] }),
  });

  if (status.error) return <ErrorBox error={status.error} />;
  if (!status.data) return <div className="text-sm text-slate-500">Loading…</div>;
  const doc = status.data.document;
  const failedJob = status.data.jobs.find((j) => j.status === "failed" || j.status === "dead");

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <Link href="/" className="text-xs text-slate-500 hover:underline">
            ← Documents
          </Link>
          <h1 className="text-xl font-semibold">{doc.filename}</h1>
          <div className="mt-1 flex items-center gap-2 text-xs text-slate-500">
            <Badge value={doc.status} /> {doc.file_kind} · {doc.page_count ?? "?"} {doc.file_kind === "spreadsheet" ? "sheet(s)" : "page(s)"} ·{" "}
            {invoices.length} invoice(s)
          </div>
        </div>
        {!done && (
          <div className="w-72">
            <Progress value={status.data.progress} />
            <div className="mt-1 text-xs text-slate-500">
              {doc.stage ?? doc.status}
              {doc.page_count ? ` · ${doc.pages_done}/${doc.page_count} pages` : ""}
            </div>
          </div>
        )}
      </div>

      {doc.status === "failed" && (
        <Card className="flex flex-wrap items-center justify-between gap-3 border-red-200 bg-red-50 p-4 text-sm text-red-800">
          <div>
            <b>{doc.error_code}</b>: {doc.error_msg}
            {failedJob && (
              <div className="text-xs">
                Job {failedJob.stage} · {failedJob.status} after {failedJob.attempts} attempt(s)
              </div>
            )}
          </div>
          {failedJob && (
            <button
              className="rounded-md bg-red-700 px-3 py-1.5 text-white hover:bg-red-600 disabled:opacity-50"
              onClick={() => retry.mutate(failedJob.id)}
              disabled={retry.isPending}
              data-testid="retry"
            >
              Retry
            </button>
          )}
        </Card>
      )}
      <ErrorBox error={retry.error ?? results.error} />
      {doc.status === "needs_review" && invoices.length === 0 && doc.error_msg && (
        <Card className="p-4 text-sm text-amber-900">{doc.error_msg}</Card>
      )}

      {invoices.length > 1 && (
        <div className="flex gap-2 overflow-x-auto pb-1">
          {invoices.map((i) => (
            <button
              key={i.id}
              onClick={() => selectInvoice(i.id)}
              className={`shrink-0 rounded-md border px-3 py-2 text-left text-xs ${
                i.id === inv?.id ? "border-blue-500 bg-blue-50" : "border-slate-200 bg-white hover:border-slate-300"
              }`}
            >
              <div className="font-medium">{i.invoice_number ?? "(no number)"}</div>
              <div className="text-slate-500">
                {i.sheet_name ?? `p.${i.page_start}${i.page_end !== i.page_start ? `–${i.page_end}` : ""}`} · {money(i.total, i.currency)}
              </div>
              <div className="mt-1">
                <Badge value={i.review_status} />
              </div>
            </button>
          ))}
        </div>
      )}

      {done && pages.data && (
        <div className="grid h-[calc(100vh-14rem)] min-h-[560px] grid-cols-1 gap-4 lg:grid-cols-2">
          <Card className="overflow-hidden">
            <DocumentViewer doc={doc} pages={pages.data} page={page} setPage={setPage} evidence={evidence?.text ?? null} />
          </Card>
          <Card className="overflow-auto p-4">
            {inv ? (
              <InvoiceEditor
                key={`${inv.id}:${inv.corrections.length}:${inv.review_status}`}
                inv={inv}
                activeField={evidence?.field ?? null}
                onEvidence={(field, text, p) => {
                  setEvidence({ field, text });
                  if (p) setPage(p);
                }}
              />
            ) : (
              <div className="text-sm text-slate-500">No invoice was extracted from this document.</div>
            )}
          </Card>
        </div>
      )}
    </div>
  );
}

export default function DocumentDetailPage() {
  return (
    <Suspense>
      <Detail />
    </Suspense>
  );
}
