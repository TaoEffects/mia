// The sources under an answer (05/12): real web pages only (some search engines give broken addresses such as
// « http:///go/v1/… », which showed up as repeated « go »), each page once, grouped by site for the icons.

export type SourcePage = { title: string; url: string; site: string };
export type SourceSite = { site: string; pages: SourcePage[] };

export function siteOf(url: string): string | null {
	try {
		const u = new URL(url);
		if (u.protocol !== 'https:' && u.protocol !== 'http:') return null;
		if (/^https?:\/\/\//i.test(url)) return null; // no host at all: « http:///go/v1/… »
		const host = u.hostname.toLowerCase().replace(/^www\./, '');
		if (!/^([a-z0-9-]+\.)+[a-z]{2,63}$/.test(host)) return null; // no dot, an IP or a local name
		return host;
	} catch {
		return null;
	}
}

export function sourcePages(sources: { title: string; url: string }[] | undefined): SourcePage[] {
	const seen = new Set<string>();
	const out: SourcePage[] = [];
	for (const s of sources ?? []) {
		const site = siteOf(s.url);
		if (!site || seen.has(s.url)) continue;
		seen.add(s.url);
		out.push({ title: s.title || site, url: s.url, site });
	}
	return out;
}

export function sourceSites(pages: SourcePage[]): SourceSite[] {
	const out: SourceSite[] = [];
	for (const p of pages) {
		const known = out.find((s) => s.site === p.site);
		if (known) known.pages.push(p);
		else out.push({ site: p.site, pages: [p] });
	}
	return out;
}
