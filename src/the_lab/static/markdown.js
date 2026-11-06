'use strict';

// Parse math before Markdown can consume TeX escapes. Code spans/fences remain code.
const mathExtension = (name, level, pattern) => ({
    name, level,
    start: src => level === 'block' ? src.search(/^ {0,3}(?:\$\$|\\\[)/m) : src.search(/\$(?=\S)|\\\(/),
    tokenizer(src) {
        const match = pattern.exec(src);
        if (!match) return;
        const text = match[1] ?? match[2];
        if (level === 'inline' && (!text.trim() || text !== text.trim())) return;
        return {type: name, raw: match[0], text, display: level === 'block'};
    },
    renderer(token) {
        const value = token.text.replace(/[&"<>]/g, c => ({'&':'&amp;', '"':'&quot;', '<':'&lt;', '>':'&gt;'}[c]));
        return `<span class="math-source" data-math="${value}" data-display="${token.display}"></span>`;
    }
});
marked.use({extensions: [
    mathExtension('displayMath', 'block', /^(?: {0,3}\$\$([\s\S]+?)\$\$| {0,3}\\\[([\s\S]+?)\\\])(?:\n|$)/),
    mathExtension('inlineMath', 'inline', /^(?:\$((?:\\.|[^\\$\n])+?)\$(?!\d)|\\\(([^\n]+?)\\\))/),
]});

const markdownCache = new Map();
function markdown(raw) {
    const source = String(raw ?? '');
    if (markdownCache.has(source)) return markdownCache.get(source);
    const fragment = DOMPurify.sanitize(marked.parse(source, {gfm: true, breaks: true}), {
        RETURN_DOM_FRAGMENT: true,
        ALLOWED_TAGS: ['p', 'br', 'strong', 'em', 'del', 's', 'code', 'pre', 'blockquote',
            'ul', 'ol', 'li', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'hr', 'a',
            'table', 'thead', 'tbody', 'tr', 'th', 'td', 'span'],
        ALLOWED_ATTR: ['href', 'title', 'class', 'align', 'start'],
        ALLOW_DATA_ATTR: true,
    });
    for (const node of fragment.querySelectorAll('.math-source[data-math]')) {
        // Only this trusted renderer can introduce math layout styles; raw HTML cannot.
        node.innerHTML = katex.renderToString(node.dataset.math, {
            displayMode: node.dataset.display === 'true', throwOnError: false,
            trust: false, strict: 'ignore', maxExpand: 1000, maxSize: 20,
        });
        node.removeAttribute('data-math');
        node.removeAttribute('data-display');
    }
    for (const table of fragment.querySelectorAll('table')) {
        const wrapper = document.createElement('div');
        wrapper.className = 'table-scroll';
        wrapper.tabIndex = 0;
        wrapper.setAttribute('role', 'region');
        wrapper.setAttribute('aria-label', 'Scrollable table');
        table.replaceWith(wrapper);
        wrapper.append(table);
    }
    for (const link of fragment.querySelectorAll('a[href]')) link.rel = 'noopener noreferrer';
    const container = document.createElement('div');
    container.append(fragment);
    const html = container.innerHTML;
    if (markdownCache.size >= 256) markdownCache.delete(markdownCache.keys().next().value);
    markdownCache.set(source, html);
    return html;
}
