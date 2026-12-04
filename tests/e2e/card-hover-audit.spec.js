import { expect, test } from './helpers/isolated-test.js';
import { gotoSite } from './helpers/site.js';

const cards = [
  '#about .about-text-card',
  '#experience .experience-content',
  '#skills-container .skill-category',
  '#github-projects-container .showcase-project-card',
  '#education .education-content',
  '#publications .publication-card',
  '#awards .award-card',
  '#blog .blog-card',
  '#recommendations .recommendation-card',
  '#certifications .certification-card',
  '#contact .contact-card',
];

for (const theme of ['light', 'dark']) {
  test.describe(`Border feedback in ${theme} mode`, () => {
    test.use({ colorScheme: theme, reducedMotion: 'reduce' });

    test.beforeEach(async ({ page }) => {
      await page.addInitScript(value => localStorage.setItem('themeMode', value), theme);
    });

    test('homepage card edges respond to the real pointer', async ({ page }) => {
      test.skip(
        !(await page.evaluate(() => matchMedia('(hover: hover) and (pointer: fine)').matches)),
        'This device has no fine hover pointer'
      );
      await gotoSite(page);
      for (const selector of cards) {
        // Deferred sections mount their contents after the visitor reaches them.
        const section = selector.startsWith('#github-projects-container')
          ? '#projects'
          : selector.split(' ')[0];
        await page.locator(section).scrollIntoViewIfNeeded();
        const card = page.locator(selector).first();
        await card.scrollIntoViewIfNeeded();
        await page.mouse.move(0, 0);
        const resting = await card.evaluate(el => getComputedStyle(el).borderTopColor);
        await expect(card, selector).toHaveCSS('border-top-style', 'solid');
        await expect(card, selector).toHaveCSS('box-shadow', 'none');
        await card.hover();
        await expect
          .poll(() => card.evaluate(el => el.matches(':hover')), { message: selector })
          .toBe(true);
        await expect(card, selector).not.toHaveCSS('border-top-color', resting);
        await expect(card, selector).toHaveCSS('box-shadow', 'none');
      }
    });

    test('standalone cards distinguish read-only panels and actions', async ({ page }) => {
      test.skip(
        !(await page.evaluate(() => matchMedia('(hover: hover) and (pointer: fine)').matches)),
        'This device has no fine hover pointer'
      );
      const cases = [
        ['/systems.html', 'article.systems-evidence-card', false],
        ['/systems.html', 'a.eng-building-card', true],
        ['/travel.html', 'button.country-pill:not(.active)', true],
        ['/monitor.html', '#tab-overview', true],
      ];
      for (const [route, selector, action] of cases) {
        await gotoSite(page, route);
        const item = page.locator(selector).first();
        await item.scrollIntoViewIfNeeded();
        await page.mouse.move(0, 0);
        const before = await item.evaluate(el => {
          const style = getComputedStyle(el);
          return [style.borderTopColor, style.backgroundColor, style.color, style.transform];
        });
        await item.hover();
        await expect.poll(() => item.evaluate(el => el.matches(':hover'))).toBe(true);
        const appearance = () =>
          item.evaluate(el => {
            const style = getComputedStyle(el);
            return [style.borderTopColor, style.backgroundColor, style.color, style.transform];
          });
        if (action) await expect.poll(appearance, { message: selector }).not.toEqual(before);
        else await expect.poll(appearance, { message: selector }).toEqual(before);
        await expect(item).toHaveCSS('box-shadow', 'none');
      }
    });

    test('composite searches draw one field boundary', async ({ page }) => {
      for (const [route, wrapper] of [
        ['/uses.html', '.uses-search'],
        ['/travel.html', '.travel-search'],
        ['/#projects', '.proj-input-group'],
      ]) {
        await gotoSite(page, route);
        const group = page.locator(wrapper).first();
        const input = group.locator('input');
        await expect(group).toHaveCSS('border-top-width', '1px');
        await expect(input).toHaveCSS('border-top-width', '0px');
        await input.focus();
        await expect(input).toBeFocused();
        await expect(input).toHaveCSS('border-top-width', '0px');
      }
    });

    test('outlined navigation controls distinguish rest, pointer hover and keyboard focus', async ({
      page,
    }) => {
      for (const [route, selector] of [
        ['/', '#theme-toggle'],
        ['/changelog', '.monitor-page-nav__theme'],
      ]) {
        await gotoSite(page, route);
        const control = page.locator(selector).first();
        await expect(control).toBeVisible();
        const expected = theme === 'light' ? 'rgb(129, 129, 136)' : 'rgb(119, 119, 126)';
        const accent = theme === 'light' ? 'rgb(0, 113, 227)' : 'rgb(41, 151, 255)';
        await expect(control).toHaveCSS('border-top-color', expected);
        await expect(control).toHaveCSS('border-top-width', '1px');
        if (await page.evaluate(() => matchMedia('(hover: hover) and (pointer: fine)').matches)) {
          const before = await control.boundingBox();
          await control.hover();
          await expect(control).toHaveCSS('border-top-color', accent);
          expect(await control.boundingBox()).toEqual(before);
          await page.mouse.move(0, 0);
        }
        await control.focus();
        await page.keyboard.press('Shift+Tab');
        await page.keyboard.press('Tab');
        await expect(control).toBeFocused();
        await expect(control).toHaveCSS('outline-color', accent);
        await expect(control).toHaveCSS('outline-width', '2px');
      }
    });
  });
}

test.describe('Homepage sections', () => {
  test.beforeEach(async ({ page }) => {
    await gotoSite(page);
  });
  test('skills section uses solid white page background', async ({ page }) => {
    await page.locator('#skills').scrollIntoViewIfNeeded();
    const skillsBg = await page
      .locator('#skills')
      .evaluate(node => getComputedStyle(node).backgroundColor);
    expect(skillsBg).toBe('rgb(255, 255, 255)');
  });

  test('all homepage sections have section subtitles', async ({ page }) => {
    const sectionsWithSubtitles = [
      '#about',
      '#education',
      '#skills',
      '#experience',
      '#engineering',
      '#projects',
      '#publications',
      '#awards',
      '#recommendations',
      '#certifications',
      '#blog',
      '#contact',
    ];

    for (const section of sectionsWithSubtitles) {
      const subtitle = page.locator(`${section} .section-subtitle`).first();
      await page.locator(section).scrollIntoViewIfNeeded();
      await expect(subtitle, `Expected subtitle in ${section}`).toBeVisible({ timeout: 15_000 });
      const text = await subtitle.textContent();
      expect(text?.trim().length).toBeGreaterThan(10);
    }
  });
});
