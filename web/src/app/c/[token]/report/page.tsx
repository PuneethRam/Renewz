"use client";

import Link from "next/link";
import { use, useEffect, useState } from "react";
import { api, type Report } from "@/lib/api";
import { FeedbackCopyView } from "@/lib/feedback-copy";
import { ReportBody } from "@/lib/report";
import { ErrorBox } from "@/lib/ui";

export default function CandidateReport({ params }: { params: Promise<{ token: string }> }) {
  const { token } = use(params);
  const base = `/c/${encodeURIComponent(token)}`;
  const [report, setReport] = useState<Report | null>(null);
  const [error, setError] = useState<unknown>(null);

  useEffect(() => {
    api<Report>(`${base}/report`, { auth: false }).then(setReport).catch(setError);
  }, [base]);

  if (error) return <ErrorBox error={error} />;
  if (!report) return <p className="muted">Loading…</p>;
  return (
    <>
      <div className="row spread">
        <div>
          <h1>Your capability report</h1>
          <p className="muted">
            {report.role.title} · {report.assignment.code} {report.assignment.title}
          </p>
        </div>
        <Link href={base}>← Back</Link>
      </div>
      <p className="muted">
        This describes the evidence in one time-boxed assignment, reviewed by a person. It is not a judgment of you
        as a person, and no decision was made automatically.
      </p>
      {report.feedback_copy && <FeedbackCopyView copy={report.feedback_copy} />}
      <ReportBody report={report} audience="candidate" />
    </>
  );
}
