"""Optional headless browser smoke against the explicit Vite UI preview, never real services."""
import argparse
from pathlib import Path
from playwright.sync_api import sync_playwright, expect


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base-url',default='http://127.0.0.1:1420')
    args=parser.parse_args()
    output=Path(__file__).resolve().parents[1]/'.runtime'
    output.mkdir(exist_ok=True)
    errors=[]
    with sync_playwright() as playwright:
        browser=playwright.chromium.launch(channel='chrome',headless=True)
        page=browser.new_page(viewport={'width':1060,'height':770},device_scale_factor=2)
        page.on('pageerror',lambda error:errors.append(str(error)))
        page.goto(args.base_url)
        page.wait_for_load_state('networkidle')
        expect(page.get_by_text('界面预览',exact=True)).to_be_visible()
        expect(page.get_by_role('switch')).to_have_count(3)
        expect(page.get_by_role('combobox')).to_have_count(0)
        page.get_by_label('Codex 密码',exact=True).fill('codex-demo-only')
        page.get_by_label('Claude 密码',exact=True).fill('claude-demo-only')
        page.get_by_role('switch',name='Codex 代理').click()
        expect(page.get_by_role('switch',name='Codex 代理')).to_be_checked()
        expect(page.get_by_label('Codex 端口',exact=True)).to_be_disabled()
        expect(page.get_by_label('Claude 密码',exact=True)).to_have_value('claude-demo-only')
        page.screenshot(path=str(output/'desktop-providers.png'),full_page=True)
        page.get_by_role('switch',name='Codex 代理').click()
        expect(page.get_by_role('switch',name='Codex 代理')).not_to_be_checked()
        page.get_by_label('Codex 端口',exact=True).fill('8767')
        expect(page.get_by_role('switch',name='Codex 代理')).to_be_disabled()
        expect(page.get_by_role('alert').first).to_contain_text('重复')
        page.get_by_label('Codex 端口',exact=True).fill('18766')
        expect(page.get_by_role('switch',name='Codex 代理')).to_be_enabled()
        page.get_by_role('button',name='运行日志',exact=True).click()
        expect(page.get_by_role('heading',name='运行日志')).to_be_visible()
        page.get_by_role('button',name='Codex',exact=True).click()
        expect(page.get_by_text('服务启动',exact=True)).to_be_visible()
        page.screenshot(path=str(output/'desktop-logs.png'),full_page=True)
        page.set_viewport_size({'width':900,'height':650})
        assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth'), 'Horizontal overflow at minimum window size'
        assert not errors,errors
        browser.close()
    print('Desktop UI browser smoke passed: provider-only controls, independent passwords, start/stop, conflict recovery and logs')


if __name__=='__main__':
    main()
