"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { api, type DocumentT } from "@/lib/api";
import { Badge, Card, Empty, ErrorBox, PageHeader, Progress, bytes } from "@/components/ui";

const ACTIVE = new Set(["queued", "processing"]);

function progressOf(d: DocumentT) {
  if (d.status === "completed" || d.status === "needs_review") return 1;
  if (d.status === "failed") return 1;
  const parse = d.page_count ? d.pages_done / d.page_count : 0;
  return d.stage === "extract" ? 0.6 + 0.2 : 0.6 * parse;
}

export default function DocumentsPage() {
  const docs = useQuery({
    queryKey: ["documents"],
    queryFn: api.listDocuments,
    // Poll while anything is still processing; stop when everything has settled.
    refetchInterval: (q) => (q.state.data?.some((d) => ACTIVE.has(d.status)) ? 1500 : false),
  });
  const stats = useQuery({ queryKey: ["stats", docs.dataUpdatedAt], queryFn: api.stats });

  const inv = stats.data?.invoices ?? {};
  const totalInv = Object.values(inv).reduce((a, b) => a + b, 0);

  return (
    <>
      <PageHeader
        title="Documents"
        subtitle="Every uploaded file, its processing status and the invoices found in it."
        action={
          <Link href="/upload" className="rounded-md bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-700">
            Upload files
          </Link>
        }
      />
      <div className="mb-6 grid grid-cols-2 gap-4 md:grid-cols-4">
        {[
          ["Documents", docs.data?.length ?? 0],
          ["Invoices extracted", totalInv],
          ["Needs review", inv.needs_review ?? 0],
          ["Failed files", stats.data?.documents.failed ?? 0],
        ].map(([label, n]) => (
          <Card key={label} className="p-4">
            <div className="text-xs uppercase tracking-wide text-slate-500">{label}</div>
            <div className="mt-1 text-2xl font-semibold">{n}</div>
          </Card>
        ))}
      </div>
      <ErrorBox error={docs.error} />
      {docs.data && docs.data.length === 0 && (
        <Empty>
          No documents yet. <Link href="/upload" className="text-blue-700 underline">Upload some files</Link> to get started.
        </Empty>
      )}
      {docs.data && docs.data.length > 0 && (
        <Card className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="border-b border-slate-200 bg-slate-50 text-left text-xs uppercase tracking-wide text-slate-500">
              <tr>
                <th className="px-4 py-3">File</th>
                <th className="px-4 py-3">Type</th>
                <th className="px-4 py-3">Pages</th>
                <th className="px-4 py-3 w-56">Progress</th>
                <th className="px-4 py-3">Status</th>
                <th className="px-4 py-3">Invoices</th>
                <th className="px-4 py-3">Uploaded</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {docs.data.map((d) => (
                <tr key={d.id} className="hover:bg-slate-50" data-testid="document-row">
                  <td className="px-4 py-3">
                    <Link href={`/documents/${d.id}`} className="font-medium text-blue-700 hover:underline">
                      {d.filename}
                    </Link>
                    <div className="text-xs text-slate-400">{bytes(d.size_bytes)}</div>
                  </td>
                  <td className="px-4 py-3 capitalize text-slate-600">{d.file_kind}</td>
                  <td className="px-4 py-3 text-slate-600">
                    {d.page_count ? (ACTIVE.has(d.status) ? `${d.pages_done}/${d.page_count}` : d.page_count) : "—"}
                  </td>
                  <td className="px-4 py-3">
                    <Progress value={progressOf(d)} failed={d.status === "failed"} />
                    <div className="mt-1 text-xs text-slate-500">
                      {d.status === "failed" ? `${d.error_code}: ${d.error_msg}` : d.stage ? `Stage: ${d.stage}` : d.error_msg ?? ""}
                    </div>
                  </td>
                  <td className="px-4 py-3">
                    <Badge value={d.status} />
                  </td>
                  <td className="px-4 py-3 text-slate-600">
                    {d.invoice_count ?? 0}
                    {(d.needs_review_count ?? 0) > 0 && <span className="ml-1 text-amber-700">({d.needs_review_count} to review)</span>}
                  </td>
                  <td className="px-4 py-3 text-xs text-slate-500">{new Date(d.created_at).toLocaleString()}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      )}
    </>
  );
}
