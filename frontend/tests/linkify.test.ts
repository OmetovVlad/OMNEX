import { test } from 'node:test'
import assert from 'node:assert/strict'
import { filePath, isLoopback, linkParts, wholeLink, withoutLine } from '../src/lib/linkify.ts'

const links = (text: string, strict = false) => linkParts(text, strict).filter((p) => p.href).map((p) => p.text)

test('текст вокруг ссылок не теряется', () => {
  for (const text of ['', 'без ссылок', 'https://a.ru', 'до https://a.ru/x, после ya.ru.', '(см. https://a.ru/b_(c)).'])
    assert.equal(linkParts(text).map((p) => p.text).join(''), text)
})

test('адреса с протоколом: знаки препинания, скобки, кавычки', () => {
  assert.deepEqual(links('Открой https://a.ru/x?a=1&b=2, потом https://b.ru.'), ['https://a.ru/x?a=1&b=2', 'https://b.ru'])
  assert.deepEqual(links('(https://a.ru/x)'), ['https://a.ru/x'])
  assert.deepEqual(links('https://ru.wikipedia.org/wiki/Omnex_(app)'), ['https://ru.wikipedia.org/wiki/Omnex_(app)'])
  assert.deepEqual(links('«https://site.ru/карта»'), ['https://site.ru/карта'])
  assert.deepEqual(links('**https://a.trycloudflare.com**'), ['https://a.trycloudflare.com'])
  assert.deepEqual(links('[https://a.ru](https://a.ru)'), ['https://a.ru', 'https://a.ru'])
  assert.deepEqual(links('{"url":"https://a.ru/ok","n":1}', true), ['https://a.ru/ok'])
  assert.deepEqual(links('\u001b[36mhttp://localhost:5173/\u001b[39m', true), ['http://localhost:5173/'])
  assert.deepEqual(links('https://$HOST/x https://<host>/x https://.../x http://'), [])
})

test('домены без протокола', () => {
  assert.deepEqual(links('ya.ru, soundl.ink и ChatGPT.com.'), ['ya.ru', 'soundl.ink', 'ChatGPT.com'])
  assert.deepEqual(links('www.example.pl пример.рф/путь demo.vercel.app/x'), ['www.example.pl', 'пример.рф/путь', 'demo.vercel.app/x'])
  assert.deepEqual(links('gta6.ru/.su/.com'), ['gta6.ru'])
  assert.equal(wholeLink('test.site.dev:8443/a'), 'https://test.site.dev:8443/a')
  assert.deepEqual(links('ya.ru https://a.ru', true), ['https://a.ru'])
})

test('localhost и адреса с портом', () => {
  assert.equal(wholeLink('localhost:5173'), 'http://localhost:5173')
  assert.equal(wholeLink('127.0.0.1:8787/#/s/1'), 'http://127.0.0.1:8787/#/s/1')
  assert.deepEqual(links('127.0.0.1 и localhost без порта'), [])
  assert.ok(isLoopback('http://localhost:5173/a') && isLoopback('http://127.0.0.1:80') && isLoopback('http://[::1]:3000/'))
  assert.ok(!isLoopback('https://localhost.ru') && !isLoopback('http://10.0.0.5:80'))
})

test('код, файлы, почта и пакеты — не ссылки', () => {
  assert.deepEqual(links('README.md main.py run.sh node.js System.IO item.link self.app 1.2.3 v2.0.io-x'), [])
  assert.deepEqual(links('me@ya.ru git@github.com:a/b.git com.example.dev org.telegram.io src/ya.ru foo.com.bar'), [])
})

test('пути к файлам в коде', () => {
  const cwd = 'D:/Projects/demo'
  assert.equal(filePath('src/components/Chat.tsx:42', cwd), 'src/components/Chat.tsx')
  assert.equal(filePath('.claude/settings.json', cwd), '.claude/settings.json')
  assert.equal(filePath('src/components/Chat.tsx'), null)
  assert.equal(filePath('D:\\Projects\\Мой проект\\a.md'), 'D:\\Projects\\Мой проект\\a.md')
  assert.equal(filePath('/d/Projects/a'), '/d/Projects/a')
  assert.equal(filePath('/home/me/demo/a.py', '/home/me/demo/'), '/home/me/demo/a.py')
  for (const value of ['npm run build', 'application/json', '/api/files', '/s/abc', 'src/**/*.ts', 'D:\\...', 'D:\\python.exe -m app', 'feat/chat', 'Chat.tsx'])
    assert.equal(filePath(value, cwd), null, value)
  assert.equal(withoutLine('a.ts:10-20'), 'a.ts')
  assert.equal(withoutLine('a.ts#L5-L9'), 'a.ts')
  assert.equal(withoutLine('C:\\a.ts:10:5'), 'C:\\a.ts')
})

test('длинные строки без пробелов разбираются быстро', () => {
  const started = performance.now()
  for (const text of ['a'.repeat(300_000), 'ab.'.repeat(100_000), 'я-'.repeat(100_000), `https://a.ru/${')'.repeat(50_000)}`]) linkParts(text)
  assert.ok(performance.now() - started < 2000)
})
