(function (global) {
  const KEYWORDS = /\b(and|as|async|await|break|class|const|continue|def|elif|else|except|export|false|finally|for|from|function|if|import|in|let|None|not|null|or|pass|return|True|False|true|try|var|while|with|yield)\b/g;

  function escapeHtml(value) {
    return String(value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function highlight(code, lang) {
    const escaped = escapeHtml(code);
    const withStrings = escaped.replace(/(&quot;.*?&quot;|&#39;.*?&#39;|`.*?`)/g, '<span class="tok-str">$1</span>');
    const withComments = withStrings.replace(/(^|\n)(\s*(#|\/\/).*)$/gm, '$1<span class="tok-cmt">$2</span>');
    const withKeys = withComments.replace(KEYWORDS, '<span class="tok-kw">$1</span>');
    return { html: withKeys, lang: lang || "text" };
  }

  function renderInline(text) {
    let html = escapeHtml(text);
    html = html.replace(/`([^`]+)`/g, "<code>$1</code>");
    html = html.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
    html = html.replace(/\*([^*]+)\*/g, "<em>$1</em>");
    html = html.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>');
    return html;
  }

  function render(markdown) {
    const source = String(markdown || "").replace(/\r\n/g, "\n");
    const fences = [];
    const protectedSource = source.replace(/```([a-zA-Z0-9_-]*)\n?([\s\S]*?)```/g, (_, lang, code) => {
      const token = "@@FENCE" + fences.length + "@@";
      fences.push({ lang: lang || "text", code: code.replace(/\n$/, "") });
      return token;
    });

    const lines = protectedSource.split("\n");
    const htmlParts = [];
    let paragraph = [];
    let list = null;

    function flushParagraph() {
      if (!paragraph.length) return;
      htmlParts.push("<p>" + paragraph.map(renderInline).join("<br>") + "</p>");
      paragraph = [];
    }

    function flushList() {
      if (!list) return;
      htmlParts.push((list.ordered ? "<ol>" : "<ul>") + list.items.map((item) => "<li>" + renderInline(item) + "</li>").join("") + (list.ordered ? "</ol>" : "</ul>"));
      list = null;
    }

    lines.forEach((line) => {
      const trimmed = line.trim();
      const fenceMatch = trimmed.match(/^@@FENCE(\d+)@@$/);
      if (fenceMatch) {
        flushParagraph();
        flushList();
        const fence = fences[Number(fenceMatch[1])];
        const painted = highlight(fence.code, fence.lang);
        htmlParts.push(
          '<figure class="code-block" data-code="' + encodeURIComponent(fence.code) + '">' +
            '<figcaption><span>' + escapeHtml(painted.lang) + '</span>' +
            '<button type="button" class="copy-btn" data-copy>Copia</button></figcaption>' +
            '<pre><code>' + painted.html + "</code></pre>" +
          "</figure>"
        );
        return;
      }
      if (!trimmed) {
        flushParagraph();
        flushList();
        return;
      }
      if (/^#{1,3} /.test(trimmed)) {
        flushParagraph();
        flushList();
        const level = trimmed.match(/^#+/)[0].length;
        htmlParts.push("<h" + level + ">" + renderInline(trimmed.replace(/^#{1,3} /, "")) + "</h" + level + ">");
        return;
      }
      if (/^>\s?/.test(trimmed)) {
        flushParagraph();
        flushList();
        htmlParts.push("<blockquote>" + renderInline(trimmed.replace(/^>\s?/, "")) + "</blockquote>");
        return;
      }
      if (/^[-*] /.test(trimmed) || /^\d+\. /.test(trimmed)) {
        flushParagraph();
        const ordered = /^\d+\. /.test(trimmed);
        if (!list || list.ordered !== ordered) {
          flushList();
          list = { ordered: ordered, items: [] };
        }
        list.items.push(trimmed.replace(ordered ? /^\d+\. / : /^[-*] /, ""));
        return;
      }
      if (/^(-{3,}|\*{3,})$/.test(trimmed)) {
        flushParagraph();
        flushList();
        htmlParts.push("<hr>");
        return;
      }
      flushList();
      paragraph.push(trimmed);
    });
    flushParagraph();
    flushList();
    const html = htmlParts.join("");

    return html || "<p></p>";
  }

  global.JarvisMarkdown = { render, escapeHtml };
})(window);
