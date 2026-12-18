"""Composed preparation for a client whose public methods execute in OneScript."""
import json
from pathlib import Path
import time

from crs_tools.direct.preparation import OPERATION_ERRORS, require_cleanup, transition
from crs_tools.changes.preparation_journal import public_snapshot
from crs_tools.direct.prepared_locks import record_created, verify_captures, verify_release
from crs_tools.changes.repository_locks import owns_capture


class Preparation:
    def __init__(self, data, invoke):
        self.data = data
        self.snapshot = data['snapshot']
        self.user = data['user_id']
        self.invoke = invoke

    def save(self, *, packet=False):
        self.invoke('checkpoint', snapshot=public_snapshot(self.snapshot), packet=packet)

    def state(self, name):
        transition(self.snapshot, name, self.save)

    def observed(self, oid):
        return self.invoke('observe', id=oid)

    def entries(self):
        return {entry['id']: entry for entry in self.snapshot['captures']}

    def verify(self, entries=None):
        for entry in self.snapshot['captures'] if entries is None else entries:
            oid = entry['id']
            verify_captures({oid: self.observed(oid)}, [entry], self.user, require_prior_date=False)

    def acquire(self):
        if self.snapshot['state'] != 'Подготовка':
            raise ValueError('Подготовка захватов уже завершена.')
        entries = self.entries()
        for obj in self.data['objects']:
            oid, version = obj['id'], obj['version']
            if oid in entries:
                self.verify([entries[oid]])
                continue
            before = self.observed(oid)
            if before is None or before['version'] != version:
                raise ValueError('Объект изменился перед захватом: ' + oid)
            new = not before['captured']
            if not new and not owns_capture(before, self.user):
                raise ValueError('Объект захвачен другим пользователем: ' + oid)
            entry = dict(id=oid, version=version, new=new, date='' if new else before['date_token'][1:])
            entries[oid] = entry
            self.snapshot['captures'].append(entry)
            if new:
                self.snapshot['order'].append(oid)
            self.save()
            if new:
                if not self.invoke('capture', id=oid):
                    raise ValueError('Не подтверждён захват: ' + oid)
                after = self.observed(oid)
                date = after['date_token'][1:] if after is not None else ''
                verify_captures({oid: after}, [dict(entry, date=date)], self.user)
                entry['date'] = date
                self.save()

    def install(self):
        if self.snapshot['state'] != 'Подготовка':
            raise ValueError('Пакет подготовки уже установлен.')
        packet = self.data['packet']
        if packet is None:
            self.state('НетИзменений')
            return
        if not set(packet['existing']) <= self.entries().keys():
            raise ValueError('Не захвачен объект итогового пакета.')
        self.save(packet=True)
        self.verify()
        self.state('Готово')

    def observe_created(self):
        existing = self.entries()
        for row in self.snapshot['created']:
            oid = row['id']
            if oid in existing:
                continue
            try:
                state = self.observed(oid)
                if owns_capture(state, self.user):
                    descriptor = self.invoke('describe', id=oid, verify_created=True)
                    record_created(self.snapshot, {oid: descriptor}, {oid: state}, self.user, self.save)
            except OPERATION_ERRORS:
                # Without an observation at confirmation, later cleanup cannot claim the capture.
                continue

    def release(self, *, created):
        entries = self.entries()
        result = dict(released=[], retained=[], errors=[])

        def retain(oid, error):
            result['retained'].append(oid)
            result['errors'].append(str(error))

        if created:
            for oid in (row['id'] for row in self.snapshot['created'] if row['id'] not in entries):
                try:
                    if owns_capture(self.observed(oid), self.user):
                        retain(oid, 'Нет подтверждённой метки захвата нового объекта: ' + oid)
                except OPERATION_ERRORS as error:
                    retain(oid, error)
        for oid in reversed(self.snapshot['order']):
            entry = entries[oid]
            if not entry['new']:
                continue
            try:
                current = self.observed(oid)
                if current is not None and current['captured']:
                    verify_release(current, entry, self.user)
                    if not self.invoke('describe', id=oid, verify_created=False):
                        raise ValueError('Не получено описание захваченного объекта: ' + oid)
                    self.save()
                    latest = self.observed(oid)
                    if latest is not None and latest['captured']:
                        verify_release(latest, entry, self.user)
                        if not self.invoke('release', id=oid):
                            raise ValueError('Не подтверждено снятие захвата: ' + oid)
                        after = self.observed(oid)
                        if after is not None and after['captured']:
                            raise ValueError('Клиент не подтвердил снятие захвата: ' + oid)
                entry['new'] = False
                try:
                    self.save()
                except OPERATION_ERRORS:
                    entry['new'] = True
                    raise
                result['released'].append(oid)
            except OPERATION_ERRORS as error:
                retain(oid, error)
        return result

    def cancel(self):
        phase = self.snapshot['state']
        if phase in ('Отправка', 'ИсходНеизвестен'):
            raise ValueError('Сначала подтвердите результат помещения; захваты сохранены.')
        placed = phase in ('Помещено', 'ПомещеноОсноваНеОбновлена')
        result = self.release(created=placed)
        if not placed:
            self.state('ЗахватыНеОсвобождены' if result['errors'] else 'Отменено')
        return result

    def commit(self):
        if self.data['restored'] or self.snapshot['state'] != 'Готово':
            raise ValueError('Подготовка не готова к помещению; повторная отправка запрещена.')
        comment = self.data['comment']
        if not isinstance(comment, str):
            raise ValueError('Нужен строковый комментарий помещения.')
        self.invoke('check_packet')
        self.verify()
        if self.invoke('head').lower() != self.data['packet']['version'].lower():
            raise ValueError('Хранилище изменилось после подготовки.')
        self.state('Отправка')
        deferred = self.data['defer']
        try:
            self.invoke('commit', comment=comment)
            self.state('Помещено' if deferred else 'ПомещеноОсноваНеОбновлена')
        except OPERATION_ERRORS:
            try:
                self.state('ИсходНеизвестен')
            except OPERATION_ERRORS:
                # The durable checkpoint still prohibits repeating the send.
                self.snapshot['state'] = 'ИсходНеизвестен'
                raise
            raise
        self.observe_created()
        if deferred:
            return
        if not self.invoke('basis_updated'):
            raise ValueError('Помещение подтверждено, основа не обновлена; захваты сохранены.')
        self.state('Помещено')
        require_cleanup(self.release(created=True))

    def finish(self):
        if not self.data['defer'] or self.snapshot['state'] != 'Помещено':
            raise ValueError('Нет подтверждённого отложенного помещения.')
        return self.release(created=True)

    def confirm(self):
        if self.snapshot['state'] not in ('ИсходНеизвестен', 'ПомещеноОсноваНеОбновлена'):
            raise ValueError('Нет неподтверждённого результата помещения или основы.')
        if self.invoke('confirm'):
            self.state('Помещено')
            require_cleanup(self.release(created=True))


def perform(data, invoke):
    operation = Preparation(data, invoke)
    if data['mode'] not in ('acquire', 'verify', 'install', 'cancel', 'commit', 'finish', 'confirm'):
        raise ValueError('Неизвестная операция подготовки.')
    result, error = None, ''
    try:
        result = getattr(operation, data['mode'])()
    except OPERATION_ERRORS as failure:
        error = str(failure)
    return dict(result=result, error=error, snapshot=public_snapshot(operation.snapshot))


def serve(request, reply_path):
    sequence = 0

    def wait_for_file(action, deadline):
        while True:
            try:
                return action()
            except (FileNotFoundError, PermissionError) as error:
                if time.monotonic() >= deadline:
                    raise TimeoutError('Не получен ответ переданного клиента.') from error
                time.sleep(0.01)

    def invoke(action, **params):
        nonlocal sequence
        sequence += 1
        print(json.dumps(dict(action=action, params=params, sequence=sequence)), flush=True)
        deadline = time.monotonic() + 600
        content = wait_for_file(lambda: reply_path.read_text(encoding='utf-8-sig'), deadline)
        wait_for_file(lambda: reply_path.unlink(missing_ok=True), deadline)
        reply = json.loads(content)
        if reply['sequence'] != sequence:
            raise ValueError('Ответ относится к другой операции подготовки.')
        if reply['error']:
            raise ValueError(reply['error'])
        return reply['value']

    print(json.dumps(dict(done=perform(request, invoke))), flush=True)


def main(argv):
    serve(json.loads(Path(argv[0]).read_text(encoding='utf-8-sig')), Path(argv[1]))
