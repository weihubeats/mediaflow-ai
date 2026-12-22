import type { ReactNode } from "react";
import { BookOpen, Database, Link2, ShieldCheck } from "lucide-react";

import { Badge } from "@/components/ui/Card";
import type { GenerationJobDetail } from "@/lib/types";

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}

function asArray(value: unknown): unknown[] {
  return Array.isArray(value) ? value : [];
}

function stringValue(value: unknown, fallback = ""): string {
  if (typeof value === "string") return value;
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  return fallback;
}

export function MaterialEvidenceTab({
  job,
  evidenceContent,
}: {
  job: GenerationJobDetail;
  evidenceContent: ReactNode;
}) {
  const artifacts = job.artifacts ?? {};
  const sourceCollection = asRecord(artifacts.source_collection);
  const sourceRecords = [
    ...asArray(sourceCollection.manifest),
    ...asArray(sourceCollection.sources),
    ...asArray(sourceCollection.items),
    ...asArray(sourceCollection.bundles),
    ...asArray(sourceCollection.documents),
    ...asArray(artifacts.sources),
  ].map((item) => asRecord(item));

  const drafting = asRecord(artifacts.article_drafting);
  const editorial = asRecord(artifacts.editorial_revision);
  const claimAttributions = [
    ...asArray(drafting.claim_attributions),
    ...asArray(asRecord(drafting.claim_attribution_report).claims),
    ...asArray(editorial.claim_attributions),
    ...asArray(asRecord(editorial.claim_attribution_report).claims),
  ].map((item) => asRecord(item));
  const duplicateViewpoints = [
    ...asArray(asRecord(artifacts.final_quality_gate).duplicate_viewpoints),
    ...asArray(editorial.duplicate_viewpoints),
  ];

  const sourceIds = Array.from(
    new Set(
      [
        ...(job.source_ids ?? []),
        ...sourceRecords
          .map((item) => stringValue(item.source_id || item.id))
          .filter(Boolean),
      ].filter(Boolean),
    ),
  );

  const evidenceCount =
    job.evidence_trace?.facts?.length ??
    asArray(asRecord(artifacts.fact_check).facts).length ??
    0;

  return (
    <div className="space-y-4">
      <div>
        <div className="text-sm font-semibold text-foreground">素材来源与证据链</div>
        <div className="mt-0.5 text-[11.5px] text-muted">
          核对本次创作使用的来源素材、事实证据与关键事实反向追踪；“编辑质量”中的观点与表达证据一并保留。
        </div>
      </div>

      <div className="grid gap-2 sm:grid-cols-3">
        <div className="rounded-lg border border-border bg-white p-3">
          <div className="flex items-center gap-1.5 text-[11px] text-muted">
            <Database size={13} /> 来源素材
          </div>
          <div className="mt-1 text-lg font-semibold text-foreground">
            {sourceIds.length || sourceRecords.length}
          </div>
        </div>
        <div className="rounded-lg border border-border bg-white p-3">
          <div className="flex items-center gap-1.5 text-[11px] text-muted">
            <Link2 size={13} /> 事实证据
          </div>
          <div className="mt-1 text-lg font-semibold text-foreground">{evidenceCount}</div>
        </div>
        <div className="rounded-lg border border-border bg-white p-3">
          <div className="flex items-center gap-1.5 text-[11px] text-muted">
            <ShieldCheck size={13} /> 断言归因 / 重复观点
          </div>
          <div className="mt-1 text-lg font-semibold text-foreground">
            {claimAttributions.length} / {duplicateViewpoints.length}
          </div>
        </div>
      </div>

      <section className="rounded-lg border border-border bg-white p-3 text-[11.5px]">
        <div className="mb-2 flex flex-wrap items-center gap-1.5 text-xs font-semibold text-foreground">
          <BookOpen size={13} className="text-primary" /> 来源素材清单
        </div>
        {sourceIds.length === 0 && sourceRecords.length === 0 ? (
          <div className="text-muted">当前 Run 未记录来源素材。</div>
        ) : (
          <div className="space-y-2">
            {sourceIds.length > 0 ? (
              <div className="flex flex-wrap gap-1">
                {sourceIds.map((id) => (
                  <Badge key={id} tone="info">
                    {id}
                  </Badge>
                ))}
              </div>
            ) : null}
            {sourceRecords.length > 0 ? (
              <div className="grid gap-2 md:grid-cols-2">
                {sourceRecords.slice(0, 12).map((source, index) => {
                  const title = stringValue(
                    source.title || source.name || source.source_title || source.source_id || source.id,
                    `素材 ${index + 1}`,
                  );
                  const url = stringValue(source.url || source.source_url || source.link);
                  const summary = stringValue(
                    source.summary || source.excerpt || source.description,
                  );
                  return (
                    <div
                      key={`${title}-${index}`}
                      className="rounded-md border border-border bg-muted-bg/20 p-2"
                    >
                      <div className="font-medium text-foreground">{title}</div>
                      {url ? (
                        <div className="mt-0.5 break-all font-mono text-[10px] text-muted">
                          {url}
                        </div>
                      ) : null}
                      {summary ? (
                        <div className="mt-1 line-clamp-3 text-[10.5px] text-muted">{summary}</div>
                      ) : null}
                    </div>
                  );
                })}
              </div>
            ) : (
              <details className="rounded border border-border bg-muted-bg/20 p-2">
                <summary className="cursor-pointer text-[11px] text-muted">
                  查看 source_collection 原始结构
                </summary>
                <pre className="mt-1 max-h-48 overflow-auto whitespace-pre-wrap text-[10.5px] text-muted">
                  {JSON.stringify(sourceCollection, null, 2)}
                </pre>
              </details>
            )}
          </div>
        )}
      </section>

      {claimAttributions.length > 0 ? (
        <section className="rounded-lg border border-border bg-white p-3 text-[11.5px]">
          <div className="mb-2 text-xs font-semibold text-foreground">
            断言归因记录（{claimAttributions.length}）
          </div>
          <ul className="space-y-1.5">
            {claimAttributions.slice(0, 12).map((claim, index) => {
              const text = stringValue(
                claim.claim_text ||
                  claim.claim ||
                  claim.sentence ||
                  claim.text ||
                  claim.statement,
                `断言 ${index + 1}`,
              );
              const status = stringValue(
                claim.required_qualifier ||
                  claim.qualification ||
                  claim.attribution_type ||
                  claim.verification_status ||
                  claim.status ||
                  claim.attribution ||
                  claim.evidence_status,
              );
              const source = [
                ...asArray(claim.source_names),
                ...asArray(claim.source_ids),
                ...asArray(claim.evidence_ids),
              ]
                .map((item) => stringValue(item))
                .filter(Boolean)
                .join(" / ") || stringValue(
                claim.source_title || claim.source_id || claim.evidence_id,
              );
              return (
                <li key={index} className="rounded-md border border-border bg-muted-bg/20 px-2.5 py-1.5">
                  <div className="flex flex-wrap items-center gap-1.5">
                    {status ? <Badge tone="info">{status}</Badge> : null}
                    {source ? (
                      <span className="font-mono text-[10.5px] text-muted">{source}</span>
                    ) : null}
                  </div>
                  <div className="mt-0.5 text-foreground">{text}</div>
                  {claim.reason || claim.scope_limit || claim.recommended_expression ? (
                    <div className="mt-0.5 text-[10.5px] text-muted">
                      归因说明：
                      {stringValue(
                        claim.reason ||
                          claim.scope_limit ||
                          claim.recommended_expression,
                      )}
                    </div>
                  ) : null}
                </li>
              );
            })}
          </ul>
        </section>
      ) : null}

      {evidenceContent}

      <details className="rounded-lg border border-border bg-white p-3 text-[11.5px]">
        <summary className="cursor-pointer text-xs font-semibold text-foreground">
          Evidence Trace 原始数据
        </summary>
        <pre className="mt-2 max-h-72 overflow-auto whitespace-pre-wrap rounded bg-muted-bg/30 p-2 text-[10.5px] text-muted">
          {JSON.stringify(job.evidence_trace ?? {}, null, 2)}
        </pre>
      </details>
    </div>
  );
}
