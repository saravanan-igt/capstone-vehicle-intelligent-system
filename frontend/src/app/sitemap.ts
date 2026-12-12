import type { MetadataRoute } from "next";

export default function sitemap(): MetadataRoute.Sitemap {
  const base = process.env.NEXT_PUBLIC_SITE_URL ?? "https://vehicleloanadvisor.app";
  const now = new Date();
  return [
    { url: `${base}/quote-audit`, lastModified: now, changeFrequency: "weekly", priority: 1.0 },
    { url: `${base}/calculators/ev-vs-petrol`, lastModified: now, changeFrequency: "weekly", priority: 0.9 },
    { url: `${base}/calculators/pcp-emi`, lastModified: now, changeFrequency: "weekly", priority: 0.9 },
    { url: `${base}/pricing`, lastModified: now, changeFrequency: "weekly", priority: 0.8 },
    { url: `${base}/register`, lastModified: now, changeFrequency: "monthly", priority: 0.7 },
    { url: `${base}/signup`, lastModified: now, changeFrequency: "monthly", priority: 0.7 },
    { url: `${base}/legal/terms`, lastModified: now, changeFrequency: "yearly", priority: 0.3 },
    { url: `${base}/legal/privacy`, lastModified: now, changeFrequency: "yearly", priority: 0.3 },
  ];
}
