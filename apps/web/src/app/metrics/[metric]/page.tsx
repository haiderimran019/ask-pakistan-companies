import type { Metadata } from "next";
import { notFound } from "next/navigation";
import { METRICS, type MetricCode, metricOf } from "@/lib/snapshot";
import { Dashboard } from "../../Dashboard";

export const dynamicParams = false;

export function generateStaticParams() {
  return METRICS.filter((m) => m.code !== "revenue").map((m) => ({ metric: m.code }));
}

export async function generateMetadata({ params }: { params: Promise<{ metric: string }> }): Promise<Metadata> {
  const { metric } = await params;
  return { title: metricOf(metric)?.name ?? "Metric" };
}

export default async function MetricPage({ params }: { params: Promise<{ metric: string }> }) {
  const { metric } = await params;
  if (!metricOf(metric)) notFound();
  return <Dashboard metric={metric as MetricCode} />;
}
