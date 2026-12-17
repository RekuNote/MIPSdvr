"""Optional Playwright + installed Chromium/Edge smoke test with synthetic data.

python check_web_browser.py --browser PATH_TO_BROWSER --output SCREENSHOT_FOLDER
"""
import argparse,json,os
from pathlib import Path
import subprocess,sys,time


def run(browser_path,output):
    from playwright.sync_api import sync_playwright
    output=Path(output);output.mkdir(parents=True,exist_ok=True)
    status=output/('fixture-'+str(os.getpid())+'.json')
    with (output/'fixture.log').open('wb') as log:
        fixture=subprocess.Popen([sys.executable,str(Path(__file__).with_name('web_fixture.py')),str(status)],stdout=log,stderr=subprocess.STDOUT)
        try:
            for _ in range(100):
                if status.exists():break
                if fixture.poll() is not None:raise RuntimeError((output/'fixture.log').read_text())
                time.sleep(.1)
            origin='http://127.0.0.1:'+str(json.loads(status.read_text())['port'])
            with sync_playwright() as playwright:
                browser=playwright.chromium.launch(executable_path=str(browser_path),headless=True)
                errors=[];page=browser.new_page(viewport={'width':1365,'height':900})
                page.on('pageerror',lambda error:errors.append(str(error)))
                page.goto(origin);page.get_by_label('Device name',exact=True).fill('Browser fixture')
                page.get_by_label('Four digit PIN').fill('1234');page.get_by_role('button',name='Connect this device').click()
                page.get_by_role('heading',name='Now Playing').wait_for();page.screenshot(path=str(output/'desktop.png'),full_page=True)
                page.get_by_role('link',name='My Shows',exact=True).click();page.get_by_role('button',name='Example series').click()
                page.get_by_label('Season',exact=True).wait_for();assert page.get_by_role('option').count()==2
                page.get_by_role('button',name='Example series S01 E01').click();page.get_by_role('button',name='Watch on DVR',exact=True).click()
                page.get_by_role('link',name='Apps',exact=True).click();page.get_by_role('button',name='Hide',exact=True).click();page.get_by_role('button',name='Show',exact=True).wait_for()
                page.get_by_role('button',name='About',exact=True).click();page.get_by_role('button',name='Clear cache').wait_for();page.get_by_role('button',name='Close',exact=True).click()
                page.locator('input[type=file]').set_input_files(dict(name='fixture.apk',mimeType='application/vnd.android.package-archive',buffer=b'fixture-apk'))
                page.get_by_role('heading',name='Install this application?').wait_for();page.get_by_text('org.example.app',exact=True).wait_for()
                assert not any(row.get('action')=='install' for row in page.request.get(origin+'/test/state').json()['calls'])
                page.get_by_role('button',name='Install application',exact=True).click();page.get_by_text('Installed.',exact=True).wait_for()
                assert any(row.get('action')=='install' for row in page.request.get(origin+'/test/state').json()['calls'])
                page.get_by_role('button',name='Close',exact=True).click()
                for view in ('guide','catalog','torrents?tab=finished','messages','settings','remote'):
                    page.goto(origin+'/#'+view);page.wait_for_timeout(700)
                    assert page.locator('[role=alert]').count()==0,(view,page.locator('[role=alert]').all_text_contents())
                page.goto(origin+'/#home');page.get_by_role('heading',name='Now Playing').wait_for()
                page.set_viewport_size(dict(width=390,height=844));page.wait_for_timeout(200)
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'),'Mobile overflow'
                page.get_by_role('button',name='Show navigation').click();page.get_by_role('link',name='My Shows',exact=True).click()
                page.get_by_role('heading',name='My Shows',exact=True).wait_for();page.screenshot(path=str(output/'mobile.png'),full_page=True)
                assert not errors,errors
                browser.close()
            return dict(desktop=True,mobile=True,pairing=True,episode_navigation=True,watch_on_dvr=True,apk_review_before_install=True)
        finally:
            fixture.terminate();fixture.wait(timeout=5);status.unlink(missing_ok=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--browser',type=Path,required=True);parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();print(json.dumps(run(args.browser,args.output)))
