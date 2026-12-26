import { mkdirSync, writeFileSync } from 'fs'
const cube = `o cube\nv -1 -1 -1\nv 1 -1 -1\nv 1 1 -1\nv -1 1 -1\nv -1 -1 1\nv 1 -1 1\nv 1 1 1\nv -1 1 1\nf 1 4 3 2\nf 5 6 7 8\nf 1 2 6 5\nf 2 3 7 6\nf 3 4 8 7\nf 4 1 5 8\n`
export default async function (page, t) {
  if (t.device) {
    // a model in Download, and the app may see it
    writeFileSync('/tmp/Test cube.obj', cube)
    t.adb('shell', 'mkdir', '-p', '/sdcard/Download/things')
    t.adb('push', '/tmp/Test cube.obj', '/sdcard/Download/things/Test cube.obj')
    if (+t.adb('shell', 'getprop', 'ro.build.version.sdk') >= 30) t.adb('shell', 'appops', 'set', 'org.mcos.opendex', 'MANAGE_EXTERNAL_STORAGE', 'allow')
    await page.reload()
    await page.waitForFunction(() => document.documentElement.dataset.ready)
  } else {
    const d = process.env.PHONE_STORAGE + '/Download/things'
    mkdirSync(d, { recursive: true })
    writeFileSync(d + '/Test cube.obj', cube)
    await page.reload()
    await page.waitForFunction(() => document.documentElement.dataset.ready)
  }
  await t.see('Test cube', 30000)
  const has3d = await page.evaluate(() => 'supports' in HTMLScriptElement && HTMLScriptElement.supports('importmap'))
  if (has3d) await page.waitForFunction(() => { const i = document.querySelector('.tile .pic img'); return i && i.src.startsWith('data:') }, null, { timeout: 60000 })
  await t.shot('library')
  await t.tap('Test cube')
  if (has3d) await page.locator('.view[data-shown]').waitFor({ timeout: 60000 })
  await t.sleep(1000)
  await t.shot('model')
  await t.back()
  await t.tap('Free online')
  await page.locator('.tile').nth(8).waitFor({ timeout: 60000 })
  await t.sleep(3000)
  await t.shot('online')
  await page.getByPlaceholder('Search Poly Haven and ambientCG').fill('bricks')
  await t.tap('Materials')
  await page.waitForFunction(() => { const n = document.querySelector('.tile .name'); return n && /brick/i.test(document.querySelector('.grid').textContent) })
  await t.sleep(800)
  await page.locator('.tile').filter({ hasText: 'ambientCG' }).first().click()
  await page.locator('.sizeb').first().waitFor({ timeout: 30000 })
  await t.shot('sizes')
  await page.locator('.sizeb').first().click()
  await t.see(/ is in your library$/, 120000)
  await t.tap('My library')
  await t.see(/PBR material/, 30000)
  await t.sleep(has3d ? 6000 : 1000)
  await t.shot('downloaded')
  await page.locator('.tile').filter({ hasText: 'PBR material' }).first().click()
  if (has3d) await page.locator('.view[data-shown]').waitFor({ timeout: 90000 })
  await t.sleep(1000)
  await t.shot('material')
}
