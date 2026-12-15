import asyncio, sys, time, json, os
from playwright.async_api import async_playwright
URL = "http://localhost:8460/"
IMG = sys.argv[1] if len(sys.argv) > 1 else "photo.jpg"
OUT = "out/ui"
DL = "out/dl"; os.makedirs(DL, exist_ok=True)
async def w2s(pg, x, y):
    return await pg.evaluate(f"(() => {{ const r = document.getElementById('cv').getBoundingClientRect(); return [{x}*cam.z+cam.tx+r.left, {y}*cam.z+cam.ty+r.top]; }})()")
async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch(args=["--no-sandbox"])
        ctx = await b.new_context(viewport={"width": 1920, "height": 1080}, accept_downloads=True)
        pg = await ctx.new_page()
        errs = []
        pg.on("pageerror", lambda e: errs.append(f"pageerror: {e}"))
        pg.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
        await pg.goto(URL)
        await pg.set_input_files("#filePhoto", IMG)
        await pg.wait_for_selector("#busy", state="visible"); await pg.wait_for_selector("#busy", state="hidden", timeout=60000)
        await pg.wait_for_timeout(500)
        print("sens", await pg.input_value("#sens"), "|", await pg.text_content("#sensNote"))
        await pg.screenshot(path=f"{OUT}_4_sens.png")
        # main outline from detection
        main = await pg.evaluate("S.shapes.find(s=>s.source==='outline')")
        xs = [q[0] for q in main['pts']]; ys = [q[1] for q in main['pts']]
        x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
        print("outline bbox mm", round(x1-x0,2), round(y1-y0,2))
        # disable the auto outline by clicking its left edge (select tool)
        sx, sy = await w2s(pg, x0, (y0+y1)/2)
        await pg.mouse.click(sx, sy)
        await pg.wait_for_timeout(300)
        print("outline enabled after click:", await pg.evaluate("S.shapes.find(s=>s.source==='outline').enabled"))
        # rectangle tool: draw a deliberately sloppy rectangle (3 mm off each side)
        await pg.keyboard.press("r")
        a = await w2s(pg, x0 + 3, y0 - 2.5); c = await w2s(pg, x1 - 2, y1 + 3)
        await pg.mouse.move(*a); await pg.mouse.down(); await pg.mouse.move(*c, steps=8); await pg.mouse.up()
        await pg.wait_for_timeout(1500)
        snapped = await pg.evaluate("S.shapes[S.shapes.length-1]")
        xs = [q[0] for q in snapped['pts']]; ys = [q[1] for q in snapped['pts']]
        print("snapped rect bbox mm", round(max(xs)-min(xs),2), round(max(ys)-min(ys),2), snapped['label'], snapped.get('radii'))
        await pg.screenshot(path=f"{OUT}_5_rect.png")
        # pick tool on the Dell logo (centre of laptop)
        await pg.keyboard.press("w")
        lc = await w2s(pg, (x0+x1)/2 + 4, (y0+y1)/2)
        await pg.mouse.click(*lc); await pg.wait_for_timeout(800)
        print("pick:", await pg.text_content("#pickInfo"))
        await pg.screenshot(path=f"{OUT}_6_pick.png")
        await pg.keyboard.press("]"); await pg.wait_for_timeout(200)
        print("pick larger:", await pg.text_content("#pickInfo"))
        await pg.keyboard.press("Enter"); await pg.wait_for_timeout(600)
        # global offset
        await pg.fill("#globalNum", "-1"); await pg.press("#globalNum", "Enter"); await pg.wait_for_timeout(600)
        await pg.keyboard.press("v")
        await pg.screenshot(path=f"{OUT}_7_offset.png")
        # zoom into a corner to inspect fillet fit
        cz = await w2s(pg, x1, y1)
        await pg.mouse.move(*cz)
        for _ in range(12): await pg.mouse.wheel(0, -240); await pg.wait_for_timeout(30)
        await pg.wait_for_timeout(300)
        await pg.screenshot(path=f"{OUT}_8_corner.png")
        # export
        async with pg.expect_download() as d:
            await pg.keyboard.press("Control+e")
        dl = await d.value; path = f"{DL}/{dl.suggested_filename}"; await dl.save_as(path)
        print("dxf saved", path, os.path.getsize(path))
        async with pg.expect_download() as d:
            await pg.keyboard.press("Control+s")
        dl = await d.value; ppath = f"{DL}/{dl.suggested_filename}"; await dl.save_as(ppath)
        print("project saved", ppath, os.path.getsize(ppath))
        state1 = await pg.evaluate("JSON.stringify({n:S.shapes.length, cuts:cutShapes().length, g:S.global})")
        # reload page and open the project
        await pg.reload(); await pg.wait_for_timeout(300)
        await pg.set_input_files("#fileProj", ppath); await pg.wait_for_selector("#busy", state="hidden", timeout=30000)
        await pg.wait_for_timeout(800)
        state2 = await pg.evaluate("JSON.stringify({n:S.shapes.length, cuts:cutShapes().length, g:S.global})")
        print("state before/after reopen", state1, state2)
        await pg.screenshot(path=f"{OUT}_9_reopen.png")
        # undo test
        print("errors:", errs)
        await b.close()
asyncio.run(main())
