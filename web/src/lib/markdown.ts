// Answers are written in Markdown (bold, lists, code, tables, links). They are turned into HTML, then cleaned
// by DOMPurify: no script, no event handler, no style, no form, no outside image. Nothing a model writes
// (or copies from a web page) can run in the page. Links open in a new tab, without telling the site who sent them.
import DOMPurify from 'dompurify';
import { Marked } from 'marked';

const marked = new Marked({ gfm: true, breaks: true, async: false });

DOMPurify.addHook('afterSanitizeAttributes', (node) => {
	if (node.tagName === 'A') {
		node.setAttribute('target', '_blank');
		node.setAttribute('rel', 'noopener noreferrer');
	}
});

const CLEAN = {
	FORBID_TAGS: ['style', 'img', 'form', 'input', 'button', 'textarea', 'select', 'iframe', 'svg', 'math'],
	FORBID_ATTR: ['style', 'class', 'id'],
};

export function render(markdown: string): string {
	return DOMPurify.sanitize(marked.parse(markdown) as string, CLEAN);
}
