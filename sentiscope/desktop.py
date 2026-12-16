"""SentiScope Windows desktop entry."""
import argparse
import ctypes
import os
import queue
import sys
import tempfile
import threading
import tkinter as tk
from tkinter import ttk, messagebox
from pathlib import Path
from contextlib import redirect_stdout

from sentiscope import workbench as w
from sentiscope.providers.settings import GO, DEFAULT, Provider, normalize
from sentiscope.messages import safe_error

GREEN='#11594e'
INK='#132f39'
MUTED='#54707a'
BG='#eef4f3'
MODES={'联合研究（按需审查）':'auto','仅统计':'off','仅联合数据':'facts',
       '单次研究':'single','独立复核':'independent'}


class App:
    def __init__(self,root):
        self.root=root
        self.events=queue.Queue()
        self.busy=False
        self.settings=None
        self.code=tk.StringVar()
        self.mode=tk.StringVar(value='联合研究（按需审查）')
        self.threads=tk.BooleanVar()
        self.status=tk.StringVar(value='就绪')
        root.title('SentiScope   /   雪球研究工作台')
        root.configure(bg=BG)
        # Keep all primary actions reachable on laptop displays.
        height = min(960, root.winfo_screenheight()-92)
        scale = min(root.winfo_fpixels('1i')/72, 1.85 if height>=910 else 1.33)
        root.tk.call('tk','scaling',scale)
        width = min(root.winfo_screenwidth()-30,round(790*scale/1.33))
        root.geometry(f'{width}x{min(height, 910 if scale>1.4 else 785)}')
        root.minsize(min(width,700),min(height,740))
        root.option_add('*Font','{Microsoft YaHei UI} 10')
        bar=tk.Frame(root,bg=GREEN,padx=26,pady=15)
        bar.pack(fill='x')
        tk.Label(bar,text='SentiScope',font=('Segoe UI',18,'bold'),bg=GREEN,fg='white').pack(side='left')
        for label,fn in [('模型设置',self.setup),('历史报告',self.history),('工作台',self.home)]:
            tk.Button(bar,text=label,command=lambda f=fn:self.nav(f),bg=GREEN,fg='white',
                      activebackground='#247669',activeforeground='white',relief='flat',bd=0,padx=10,cursor='hand2').pack(side='right')
        self.progress=ttk.Progressbar(root,mode='indeterminate')
        self.progress.pack(side='bottom',fill='x')
        tk.Label(root,textvariable=self.status,bg=BG,fg=GREEN,anchor='w',padx=30,pady=12,wraplength=650).pack(side='bottom',fill='x')
        frame=tk.Frame(root,bg='white')
        frame.pack(fill='both',expand=True,padx=24,pady=(18,0))
        self.canvas=tk.Canvas(frame,bg='white',highlightthickness=0)
        scroll=ttk.Scrollbar(frame,orient='vertical',command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right',fill='y')
        self.canvas.pack(fill='both',expand=True)
        self.body=tk.Frame(self.canvas,bg='white',padx=28,pady=14)
        win=self.canvas.create_window(0,0,anchor='nw',window=self.body)
        self.canvas.bind('<Configure>',lambda e:self.canvas.itemconfigure(win,width=e.width))
        self.body.bind('<Configure>',lambda e:self.canvas.configure(scrollregion=self.canvas.bbox('all')))
        root.bind('<MouseWheel>',self.wheel)
        try:
            self.settings=w.config()
        except Exception:
            self.status.set('无法读取本机配置，请重新设置')
        (self.home if self.settings else self.setup)()
        root.after(120,self.poll)
        root.protocol('WM_DELETE_WINDOW',self.close)

    def wheel(self,event):
        if self.body.winfo_height()>self.canvas.winfo_height() and not isinstance(event.widget,(tk.Listbox,ttk.Combobox)):
            self.canvas.yview_scroll(-int(event.delta/120),'units')

    def close(self):
        if not self.busy or messagebox.askyesno('结束任务','关闭将中断当前任务，确定退出？'):
            self.root.destroy()

    def nav(self,fn):
        if not self.busy:
            fn()

    def clear(self,title):
        for child in self.body.winfo_children():
            child.destroy()
        self.canvas.yview_moveto(0)
        self.label(title,18,INK,True)

    def label(self,text,size=10,color=MUTED,bold=False):
        tk.Label(self.body,text=text,fg=color,bg='white',font=('Microsoft YaHei UI',size,'bold' if bold else 'normal'),
                 wraplength=590,justify='left',anchor='w').pack(fill='x',pady=(6,4))

    def button(self,label,fn,primary=False):
        tk.Button(self.body,text=label,command=lambda:self.nav(fn),bg=GREEN if primary else BG,
                  fg='white' if primary else GREEN,relief='flat',bd=0,pady=8,cursor='hand2').pack(fill='x',pady=(9,0))

    def entry(self,var,secret=False):
        box=tk.Entry(self.body,textvariable=var,show='●' if secret else '',relief='flat',
                     highlightthickness=1,highlightbackground='#c9d9d6',highlightcolor=GREEN,fg=INK)
        box.pack(fill='x',ipady=6,pady=2)
        return box

    def setup(self):
        self.clear('连接模型服务')
        self.label('支持 OpenAI 兼容服务。先读取可用模型，再选择要使用的模型。')
        saved,key,token=self.settings or (Provider(GO,DEFAULT),'','')
        base=tk.StringVar(value=saved.base)
        secret=tk.StringVar(value=key)
        market=tk.StringVar(value=token)
        self.label('Base URL')
        self.entry(base)
        self.label('API Token')
        self.entry(secret,True)
        self.label('行情 Token · Tushare，可选')
        self.entry(market,True)
        def fetch():
            try:
                p=Provider(normalize(base.get()),DEFAULT)
            except ValueError as exc:
                return self.status.set(str(exc))
            k=secret.get().strip()
            if not k:
                return self.status.set('请输入 API Token')
            def loaded(ids):
                if base.get().strip().rstrip('/')!=current or secret.get().strip()!=k:
                    return self.status.set('连接信息已修改，请重新获取')
                combo.configure(values=ids)
                combo.set(next((x for x in (saved.model,DEFAULT) if x in ids),ids[0]))
                self.status.set(f'连接成功 · 可用模型 {len(ids)} 个')
            current=base.get().strip().rstrip('/')
            self.run('正在读取模型列表',lambda:p.models(k),loaded)
        self.button('获取模型列表',fetch)
        combo=ttk.Combobox(self.body,state='readonly',height=10)
        combo.pack(fill='x',pady=(10,2),ipady=4)
        def reset(*args):
            combo.set('')
            combo.configure(values=[])
        base.trace_add('write',lambda *_:secret.set(''))
        secret.trace_add('write',reset)
        def save():
            if not combo.get():
                return self.status.set('请先获取模型列表并选择模型')
            try:
                settings=(Provider(base.get(),combo.get()),secret.get().strip(),market.get().strip())
                w.save_config(*settings)
            except Exception:
                return self.status.set('保存失败，请检查地址、模型和本地目录权限')
            self.settings=settings
            self.status.set('配置已加密保存在当前 Windows 用户下')
            self.home()
        self.button('保存并进入工作台',save,True)
        self.label('更换服务地址会清空原密钥。密钥仅保存在本机当前用户下。',9)

    def home(self):
        if not self.settings:
            return self.setup()
        self.clear('研究一个标的')
        self.label('输入股票代码、板块代码或雪球链接。首次采集时请在专用 Edge 窗口登录雪球。')
        self.label('股票或板块代码',11,INK,True)
        box=self.entry(self.code)
        box.focus_set()
        box.bind('<Return>',lambda _:self.nav(self.start))
        self.label('例如   601318   /   SH510300   /   BK0088',9)
        self.label('研究模式',11,INK,True)
        ttk.Combobox(self.body,textvariable=self.mode,state='readonly',values=list(MODES)).pack(fill='x',ipady=4)
        tk.Checkbutton(self.body,text='同时读取楼内回复（用时较长）',variable=self.threads,bg='white',fg=INK).pack(anchor='w',pady=8)
        self.button('采集最新讨论并分析',self.start,True)
        self.button('打开雪球选股 · 网页悬浮入口',self.browse)
        self.button('打开该代码最近报告 · 不联网',self.latest)
        self.label('当前模型   '+self.settings[0].model,10,GREEN,True)
        self.label('采集至可见列表上限。分析会将脱敏发言发送给所选服务，可能产生费用。历史报告可直接打开。',9)

    def browse(self):
        def picked(code):
            if code:
                self.code.set(code)
                self.root.deiconify()
                self.root.lift()
                self.status.set('已选择 '+code+'，确认后开始分析')
                if messagebox.askyesno('确认分析','采集并分析 '+code+' ？将调用已选模型并可能产生费用。'):
                    self.start()
            else:
                self.status.set('雪球窗口已关闭')
        self.run('在专用 Edge 中打开股票页，点击右下角 SentiScope 按钮',w.browse,picked)

    def parse(self):
        try:
            return w.stock(self.code.get())
        except argparse.ArgumentTypeError:
            self.status.set('请输入正确代码，例如 SH601318 或 BK0088')

    def start(self,resume=None):
        code=self.parse()
        if not code:
            return
        mode=MODES[self.mode.get()]
        threads=self.threads.get()
        def ready(page):
            self.status.set('完成 · '+str(page.parent.name))
            os.startfile(page)
        self.run('准备分析 '+code,lambda:w.analyze(code,self.settings,mode,threads,self.notify,resume),ready)

    def latest(self):
        code=self.parse()
        if code:
            files=sorted((w.HOME/'runs').glob(code+'_*/index.html'))
            if files:
                os.startfile(files[-1])
            else:
                self.status.set('暂无该标的的本地报告')

    def history(self):
        self.clear('历史报告')
        self.label('双击打开，无需联网。已采集但未完成的任务可以继续分析。')
        files=sorted((w.HOME/'runs').glob('*/messages.jsonl'),key=lambda f:f.stat().st_mtime,reverse=True)
        listing=tk.Listbox(self.body,relief='flat',bg=BG,fg=INK,height=11,selectbackground=GREEN)
        listing.pack(fill='both',expand=True,pady=10)
        for f in files:
            listing.insert('end','  '+f.parent.name+('    已生成' if (f.parent/'index.html').exists() else '    待分析'))
        def use(resume=False):
            if not listing.curselection():
                return self.status.set('请先选择一条记录')
            folder=files[listing.curselection()[0]].parent
            if resume:
                if not self.settings:
                    return self.setup()
                self.code.set(folder.name.split('_')[0])
                if messagebox.askyesno('继续分析','复用本地发言，按当前配置更新该报告，可能产生模型费用。'):
                    self.start(folder)
            elif (folder/'index.html').exists():
                os.startfile(folder/'index.html')
            else:
                self.status.set('当前任务还未生成报告')
        listing.bind('<Double-Button-1>',lambda _:self.nav(use))
        self.button('打开报告',use,True)
        self.button('继续分析选中数据 · 不重新采集',lambda:use(True))
        self.button('打开数据目录',lambda:os.startfile(w.HOME))

    def notify(self,text):
        self.events.put((None,text))

    def write(self,text):
        if '第 ' in text or '等待' in text or '登录' in text:
            self.notify(text.strip())

    def flush(self):
        pass

    def run(self,label,task,done):
        self.busy=True
        self.status.set(label)
        self.progress.start()
        def worker():
            try:
                with redirect_stdout(self):
                    value=task()
                self.events.put((done,value))
            except Exception as exc:
                reason=str(exc) if type(exc) in (ValueError,RuntimeError) else type(exc).__name__+' · 请检查网络、Edge 和登录状态'
                self.events.put((self.show_error,safe_error(reason, self.settings[1:] if self.settings else ())))
        threading.Thread(target=worker,daemon=True).start()

    def show_error(self, reason):
        self.status.set('任务停止 · 请查看错误详情')
        messagebox.showerror('任务错误详情', reason, parent=self.root)

    def poll(self):
        self.root.after(120,self.poll)
        while not self.events.empty():
            fn,value=self.events.get()
            if fn:
                self.busy=False
                self.progress.stop()
                fn(value)
            else:
                self.status.set(value)


def main():
    ctypes.windll.user32.SetProcessDPIAware()
    if '--self-test' in sys.argv:
        with tempfile.TemporaryDirectory() as folder:
            w.HOME = Path(folder)
            self_test(w.HOME)
        return
    w.HOME.mkdir(parents=True,exist_ok=True)
    root=tk.Tk()
    app=App(root)
    root.mainloop()


def self_test(path):
    from sentiscope.reporting.report import render
    root = tk.Tk()
    root.withdraw()
    try:
        app = App(root)
        w.save_config(Provider(GO,DEFAULT),'dummy','',path)
        assert w.config(path)[1]=='dummy'
        row=dict(symbol='BK0088',message_id='1',message_type='post',published_at='2026-12-10T10:00:00+08:00',text='测试',sentiment='中性')
        assert render([row],path,path).exists()
        with w.sync_playwright() as pw:
            ctx=pw.chromium.launch_persistent_context(str(path/'test'),channel='msedge',headless=True)
            try:
                tab=ctx.new_page()
                tab.set_content('<body></body>')
                tab.evaluate(w.BUTTON)
                tab.locator('#sentiscope-panel').click()
                assert tab.evaluate("document.getElementById('sentiscope-panel').dataset.selected") is not None
            finally:
                ctx.close()
        app.settings=(Provider(GO,DEFAULT),'dummy','')
        for view in [app.setup,app.home,app.history]:
            view()
            root.update()
    finally:
        root.destroy()


if __name__=='__main__':
    main()
