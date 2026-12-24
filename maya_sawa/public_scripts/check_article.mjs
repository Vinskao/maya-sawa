// Runs the site's own article check (frontend src/scripts/work/writingGuide.ts, the one source of the rules) on a Markdown file.
//
//     node --experimental-strip-types maya_sawa/public_scripts/check_article.mjs <frontend repo> article.md
//
// Prints OK (exit 0) or NG with every problem (exit 1). Needs Node 22.6 or newer and nothing installed. docs/CLAUDE_WEEKLY_TECH_ARTICLE.md
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { pathToFileURL } from 'node:url';

const [frontend, article] = process.argv.slice(2);
if (!frontend || !article) {
  console.log('usage: node --experimental-strip-types check_article.mjs <frontend repo> article.md');
  process.exit(2);
}
const { auditArticle } = await import(pathToFileURL(resolve(frontend, 'src/scripts/work/writingGuide.ts')).href);
const markdown = readFileSync(article, 'utf8');
const problems = auditArticle(markdown);
const length = [...markdown.replace(/^---[\s\S]*?\n---/, '').replace(/^```[\s\S]*?^```/gm, '').replace(/\s/g, '')].length;
console.log(problems.length ? `NG\n- ${problems.join('\n- ')}` : 'OK：符合網站的撰稿規範');
console.log(`正文 ${length} 字（不含程式碼與流程圖）`);
process.exit(problems.length ? 1 : 0);
