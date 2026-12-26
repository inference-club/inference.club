import { expect, test } from '@playwright/test'

// The machine map. Needs `manage.py seed_design_data` and `seed_fleet_demo`.
test.describe('machine map', () => {
  test.beforeEach(async ({ page, isMobile }) => {
    test.skip(!!isMobile, 'phones open on cards')
    await page.addInitScript(() => localStorage.setItem('fleet-view', 'map'))
    await page.goto('/dashboard', { waitUntil: 'domcontentloaded' })
    await expect(page.getByTestId('station-ember')).toBeVisible({ timeout: 30_000 })
    await page.waitForTimeout(600)
  })

  const where = (page: import('@playwright/test').Page) =>
    page.getByTestId('station-ember').boundingBox().then(b => ({ x: Math.round(b!.x), w: Math.round(b!.width) }))

  test('drags without opening what was under the pointer', async ({ page }) => {
    const before = await where(page)
    const row = (await page.getByTestId('service-mistral').boundingBox())!
    await page.mouse.move(row.x + 40, row.y + 10)
    await page.mouse.down()
    await page.mouse.move(row.x + 100, row.y + 40, { steps: 6 })
    await page.mouse.up()
    expect((await where(page)).x).toBeGreaterThan(before.x + 40)
    expect(page.url()).toMatch(/\/dashboard$/)
  })

  test('zooms with the wheel and the button, and fits again', async ({ page }) => {
    const before = await where(page)
    const map = (await page.getByTestId('fleet-map').boundingBox())!
    await page.mouse.move(map.x + 200, map.y + 200)
    await page.keyboard.down('Control')
    await page.mouse.wheel(0, -120)
    await page.keyboard.up('Control')
    await page.getByRole('button', { name: 'Zoom in' }).click()
    await page.waitForTimeout(450)
    expect((await where(page)).w).toBeGreaterThan(before.w * 1.4)
    await page.getByRole('button', { name: 'Show everything' }).click()
    await page.waitForTimeout(450)
    expect((await where(page)).w).toBe(before.w)
  })

  test('a model opens in its playground', async ({ page }) => {
    await page.getByTestId('service-mistral').click()
    await expect(page).toHaveURL(/\/dashboard\/playground\?model=/, { timeout: 30_000 })
  })

  test('plays a video and opens a 3D model in place', async ({ page }) => {
    await page.getByTestId('station-ash').getByRole('button', { name: 'Play' }).click()
    await expect(page.getByTestId('station-ash').locator('video')).toBeVisible()
    await page.getByTestId('station-elm').getByRole('button', { name: 'Open the 3D model' }).click()
    await expect(page.getByTestId('station-elm').locator('canvas')).toBeVisible({ timeout: 20_000 })
  })
})
