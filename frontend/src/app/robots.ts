import type { MetadataRoute } from "next";

export default function robots(): MetadataRoute.Robots {
  const base = process.env.NEXT_PUBLIC_SITE_URL ?? "https://vehicleloanadvisor.app";
  return {
    rules: {
      userAgent: "*",
      allow: ["/", "/quote-audit", "/calculators/", "/pricing", "/register", "/signup", "/legal/"],
      disallow: ["/api/", "/admin/", "/audit", "/platform", "/leads"],
    },
    sitemap: `${base}/sitemap.xml`,
  };
}
