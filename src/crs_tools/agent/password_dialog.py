"""One-shot password entry for a repository account, outside the sign-in cache."""

import tkinter as tk
from tkinter import simpledialog, ttk


class PasswordDialog(simpledialog.Dialog):
    def __init__(self, parent, target):
        self.target = target
        super().__init__(parent, 'CRS Tools — новый пароль')

    def body(self, master):
        action = {'create': 'Создание пользователя', 'update': 'Смена пароля',
                  'save': 'Сохранение пароля подключения'}[self.target['operation']]
        title = (f"{action}  ·  {self.target['username']}\n"
                 f"Хранилище: {self.target['repository']}\n{self.target['url']}")
        ttk.Label(master, text=title, wraplength=480).grid(
            row=0, columnspan=3, sticky='w', padx=6, pady=8)
        self.fields = []
        self.buttons = []
        self.empty = tk.BooleanVar(master)
        self.visible = tk.BooleanVar(master)
        self.message = tk.StringVar(master)
        self.confirm_save = None
        for row, label in enumerate(('Новый пароль', 'Повторите пароль'), 1):
            ttk.Label(master, text=label).grid(row=row, column=0, sticky='w', padx=6)
            field = ttk.Entry(master, show='*', width=32, exportselection=False)
            field.grid(row=row, column=1, padx=4, pady=4)
            self.fields.append(field)
            button = ttk.Button(master, text='Вставить', command=lambda f=field: self.paste(f))
            button.grid(row=row, column=2, padx=6)
            self.buttons.append(button)
            menu = tk.Menu(field, tearoff=False)
            menu.add_command(label='Вставить', command=lambda f=field: self.paste(f))
            field.bind('<Button-3>', lambda e, m=menu: m.tk_popup(e.x_root, e.y_root))
            field.bind('<<Paste>>', lambda e: self.paste(e.widget))
            # Windows uses the physical V key even when Tk reports Cyrillic м.
            if master.tk.call('tk', 'windowingsystem') == 'win32':
                field.bind('<Control-KeyPress>', self._shortcut)
        ttk.Checkbutton(master, text='Показать пароль', variable=self.visible,
                        command=self._visibility).grid(row=3, column=0, sticky='w', padx=6, pady=6)
        ttk.Checkbutton(master, text='Задать пустой пароль', variable=self.empty,
                        command=self._toggle_empty).grid(row=3, column=1, columnspan=2, sticky='w')
        ttk.Label(master, textvariable=self.message, foreground='#ad2424').grid(
            row=4, columnspan=3, sticky='w', padx=6)
        if self.target['operation'] == 'save':
            self.confirm_save = tk.BooleanVar(master)
            name = self.target['password_env']
            destination = (f'Переменная Windows {name} текущего пользователя. Пароль будет храниться открытым текстом.'
                           if name else 'Диспетчер учётных данных Windows текущего пользователя.')
            ttk.Label(master, wraplength=480, text=destination + '\nПрофили: ' + ', '.join(
                self.target['profiles'])).grid(row=5, columnspan=3, sticky='w', padx=6)
            ttk.Checkbutton(master, text='Сохранить локально с заменой прежнего значения',
                            variable=self.confirm_save).grid(row=6, columnspan=3, sticky='w', padx=6, pady=6)
        return self.fields[0]

    def _shortcut(self, event):
        if event.keycode == 0x56:
            return self.paste(event.widget)

    def paste(self, field):
        if self.empty.get():
            return 'break'
        try:
            text = field.clipboard_get()
        except tk.TclError:
            text = ''
        if not text or any(c in text for c in '\r\n\0'):
            self.message.set('Для вставки нужен непустой текст в одну строку.')
            return 'break'
        if field.selection_present():
            start = field.index('sel.first')
            field.delete(start, 'sel.last')
            field.icursor(start)
        field.insert('insert', text)
        field.focus_set()
        self.message.set('')
        return 'break'

    def _visibility(self):
        for field in self.fields:
            field.configure(show='' if self.visible.get() else '*')

    def _toggle_empty(self):
        for field in self.fields:
            field.delete(0, 'end')
        for widget in self.fields + self.buttons:
            widget.state(['disabled' if self.empty.get() else '!disabled'])
        self.message.set('')

    def validate(self):
        if self.confirm_save is not None and not self.confirm_save.get():
            self.message.set('Подтвердите сохранение для указанных профилей.')
            return False
        if self.empty.get():
            return True
        first, second = (field.get() for field in self.fields)
        if not first:
            self.message.set('Введите пароль или явно выберите пустой пароль.')
        elif first != second:
            self.message.set('Пароли не совпадают.')
        else:
            return True
        return False

    def apply(self):
        self.result = '' if self.empty.get() else self.fields[0].get()
