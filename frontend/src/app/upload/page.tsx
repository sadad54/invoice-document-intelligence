"use client";

import { useQueries, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useCallback, useRef, useState } from "react";
import { api, uploadFile, type UploadResult } from "@/lib/api";
import { Badge, Card, PageHeader, Progress, bytes } from "@/components/ui";

const ACCEPT = ".pdf,.png,.jpg,.jpeg,.tif,.tiff,.xlsx,.xls,.csv";

type Item = { key: string; file: File; upload: number; result?: UploadResult; error?: string };

export default function UploadPage() {
  const [items, setItems] = useState<Item[]>([]);
  const [drag, setDrag] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const qc = useQueryClient();

  const update = (key: string, patch: Partial<Item>) =>
    setItems((xs) => xs.map((x) => (x.key === key ? { ...x, ...patch } : x)));

  const start = useCallback(
    (files: FileList | File[]) => {
      const fresh = Array.from(files).map((file) => ({ key: `${file.name}-${file.size}-${crypto.randomUUID()}`, file, upload: 0 }));
      setItems((xs) => [...fresh, ...xs]);
      // Uploads run concurrently, each with its own progress bar.
      fresh.forEach((it) =>
        uploadFile(it.file, (p) => update(it.key, { upload: p }))
          .then((result) => {
            update(it.key, { upload: 1, result });
            qc.invalidateQueries({ queryKey: ["documents"] });
          })
          .catch((e: Error) => update(it.key, { error: e.message })),
      );
    },
    [qc],
  );

  // Processing progress for every accepted file, polled until it settles.
  const statuses = useQueries({
    queries: items.map((it) => ({
      queryKey: ["status", it.result?.document_id],
      queryFn: () => api.status(it.result!.document_id!),
      enabled: !!it.result?.document_id,
      refetchInterval: (q: { state: { data?: { document: { status: string } } } }) =>
        ["completed", "needs_review", "failed"].includes(q.state.data?.document.status ?? "") ? false : 1000,
    })),
  });

  return (
    <>
      <PageHeader title="Upload" subtitle="PDF, PNG, JPG, TIFF (multi-page), XLSX, XLS or CSV. Several files at once is fine." />
      <div
        onDragOver={(e) => {
          e.preventDefault();
          setDrag(true);
        }}
        onDragLeave={() => setDrag(false)}
        onDrop={(e) => {
          e.preventDefault();
          setDrag(false);
          if (e.dataTransfer.files.length) start(e.dataTransfer.files);
        }}
        onClick={() => input.current?.click()}
        className={`cursor-pointer rounded-xl border-2 border-dashed p-12 text-center transition ${
          drag ? "border-blue-500 bg-blue-50" : "border-slate-300 bg-white hover:border-slate-400"
        }`}
        data-testid="dropzone"
      >
        <p className="text-lg font-medium text-slate-800">Drop files here</p>
        <p className="mt-1 text-sm text-slate-500">or click to choose. Up to 50 MB each.</p>
        <input
          ref={input}
          type="file"
          multiple
          accept={ACCEPT}
          className="hidden"
          data-testid="file-input"
          onChange={(e) => {
            if (e.target.files?.length) start(e.target.files);
            e.target.value = "";
          }}
        />
      </div>

      {items.length > 0 && (
        <Card className="mt-6 divide-y divide-slate-100">
          {items.map((it, i) => {
            const st = statuses[i]?.data;
            const rejected = it.result && !it.result.accepted;
            const failed = !!it.error || rejected || st?.document.status === "failed";
            const value = it.result?.accepted ? 0.15 + 0.85 * (st?.progress ?? 0) : 0.15 * it.upload;
            return (
              <div key={it.key} className="grid grid-cols-12 items-center gap-4 px-4 py-3 text-sm" data-testid="upload-row">
                <div className="col-span-4 truncate">
                  <div className="truncate font-medium">{it.file.name}</div>
                  <div className="text-xs text-slate-400">{bytes(it.file.size)}</div>
                </div>
                <div className="col-span-4">
                  <Progress value={failed ? 1 : value} failed={failed} />
                  <div className="mt-1 text-xs text-slate-500">
                    {it.error ??
                      (rejected
                        ? `${it.result!.error_code}: ${it.result!.error}`
                        : !it.result
                          ? `Uploading ${Math.round(it.upload * 100)}%`
                          : it.result.duplicate
                            ? "Already uploaded (same file); showing the existing document"
                            : st?.document.status === "failed"
                              ? `${st.document.error_code}: ${st.document.error_msg}`
                              : st?.document.stage
                                ? `Stage: ${st.document.stage}${st.document.page_count ? ` · ${st.document.pages_done}/${st.document.page_count} pages` : ""}`
                                : st?.document.status === "queued" ? "Queued" : "")}
                  </div>
                </div>
                <div className="col-span-2">
                  <Badge value={failed ? "failed" : st?.document.status ?? (it.result ? "queued" : "uploading")} />
                </div>
                <div className="col-span-2 text-right">
                  {it.result?.document_id && (
                    <Link href={`/documents/${it.result.document_id}`} className="text-blue-700 hover:underline">
                      Open
                    </Link>
                  )}
                </div>
              </div>
            );
          })}
        </Card>
      )}
    </>
  );
}
