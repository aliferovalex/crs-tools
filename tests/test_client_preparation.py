from unittest import TestCase

from crs_tools.direct.client_preparation import perform


class ClientPreparationTests(TestCase):
    def test_failed_checkpoints_after_send_preserve_unknown_outcome(self):
        data = dict(mode='commit', snapshot=dict(state='Готово', captures=[], order=[], created=[]),
                    user_id='owner', restored=False, defer=False, comment='', packet=dict(version='head'))
        checkpoints = []
        sends = []

        def invoke(action, **params):
            if action == 'checkpoint':
                phase = params['snapshot']['state']
                if phase != 'Отправка':
                    raise OSError('journal unavailable')
                checkpoints.append(phase)
            elif action == 'head':
                return 'head'
            elif action == 'commit':
                self.assertEqual(checkpoints, ['Отправка'])
                sends.append(params['comment'])
            elif action != 'check_packet':
                self.fail(f'unexpected callback: {action}')

        result = perform(data, invoke)
        self.assertEqual(result['snapshot']['state'], 'ИсходНеизвестен')
        self.assertEqual(result['error'], 'journal unavailable')
        second = perform(dict(data, snapshot=result['snapshot']), invoke)
        self.assertIn('повторная отправка запрещена', second['error'])
        self.assertEqual(sends, [''])
