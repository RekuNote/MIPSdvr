"""Original error text, placeholders and session resource composition."""
import os
from pathlib import Path
import sys
import tempfile
import unittest

PROJECT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(PROJECT/'tools'))
from central_menu_resources import Value,load,dump,LOCALES
from error_support_copy import ISSUES,SD_ROOT,display_text,rewrite,rewrite_sd,prepare
from settings_autoboot import natural,string
from parse_brf import parse

PHONE='%(RuntimeResource.PHONE_CUSTOMER_SUPPORT_NUMBER)'
SUPPORT='%(RuntimeResource.CUSTOMER_SUPPORT_NAME)'
URL='%(RuntimeResource.URL_ERROR)'
NL=r'\u000A'

class ErrorSupportCopy(unittest.TestCase):
    def test_c501_preserves_body_and_actual_code(self):
        body='There was an unexpected problem. (C501)'
        text=body+NL*2+f'If you continue to receive this message, please contact {SUPPORT} at {PHONE}.'
        expected=(body+NL*2+'If you continue to receive this message, please visit '+ISSUES+
                  ', open a New issue and include Error Code (C501).')
        self.assertEqual(display_text('QUERY_ERROR_OVERLAY_BODY_TEXT',text),expected)
        self.assertEqual(display_text('QUERY_ERROR_OVERLAY_BODY_TEXT',expected),expected)

    def test_native_error_and_message_code_placeholders_survive(self):
        for code in ('%ERROR_CODE%','%MSG_ID%'):
            text=f'Unable to find %SOURCE_DVR_NAME%. ({code})'+NL*2+f'For more info, visit {URL}/{code}'
            new=display_text('MSG_C423_BODY',text)
            self.assertTrue(new.startswith(f'Unable to find %SOURCE_DVR_NAME%. ({code})'))
            self.assertIn(f'include Error Code ({code}).',new)
            self.assertNotIn(URL,new)

    def test_support_alternatives_and_hanging_contact_are_not_duplicated(self):
        for text in (
            'An app failed. (V313)'+NL*2+'Please try again.'+NL*2+
                'If you continue to experience this problem, contact'+NL+f'{SUPPORT} at {PHONE}.',
            'An app failed. (V205)'+NL*2+'Please try again.'+NL*2+
                'If you continue to experience this problem, contact %NAME% at %PHONE%.'+NL*2+
                'For more info, visit %URL_CUSTOMER_SUPPORT%'):
            new=display_text('ERROR_BODY',text)
            self.assertEqual(new.count(ISSUES),1)
            self.assertNotIn('contact',new)
            self.assertIn('Please try again.',new)
            self.assertNotIn('%PHONE%',new)

    def test_privacy_service_purchase_help_and_ids_stay_unchanged(self):
        cases=[('MSG_M307_BODY',f'Privacy Policy information. (%MSG_ID%) Please contact {SUPPORT} at {PHONE}. For more info, visit {URL}'),
               ('MSG_M63_BODY',f'An active service account is required. Call {PHONE}.'),
               ('PURCHASE_BODY',f'To purchase, call {PHONE}.'),
               ('RECORDING_AND_STREAMING_RECORDINGS_BODY_TEXT',f'Upgrade your plan at %(RuntimeResource.URL_CUSTOMER_SUPPORT). A channel may have a problem.'),
               ('REMOTE_HELP',f'Part 5 pairs an RF remote control with your box. For more info, visit {URL}.'),
               ('PHONE_CUSTOMER_SUPPORT_NUMBER',PHONE)]
        for key,text in cases:
            with self.subTest(key=key):self.assertEqual(display_text(key,text),text)

    def test_inline_list_support_removes_only_phone_clause(self):
        for phone in (PHONE,'${PHONE_CUSTOMER_SUPPORT_NUMBER}'):
            text=('<tvml> Cannot watch now. (V70) <ul><li>Check the network.</li>'
                  '<li>Check the account. (If not, please call '+phone+'.) </li></ul>'
                  ' <br/> For more info, visit ${URL_ERROR}/V70 </tvml>')
            new=display_text('ERROR_BODY',text)
            self.assertIn('<ul><li>Check the network.</li><li>Check the account. </li></ul>',new)
            self.assertEqual(new.count('<tvml>'),new.count('</tvml>'))
            self.assertIn('Error Code (V70)',new)
            self.assertNotIn(phone,new)

    def test_dismissal_instruction_is_preserved_and_uncoded_error_is_honest(self):
        text='A software update is needed. (S352)'+NL*2+f'For more info, visit {URL}/S352'+NL*2+'Press BACK to dismiss this message.'
        new=display_text('MSG_S352_BODY',text)
        self.assertIn('Press BACK to dismiss this message.',new)
        self.assertTrue(new.endswith('Error Code (S352).'))
        new=display_text('MUSIC_PHOTOS_SERVICE_ERROR_BODY','Unable to play audio.'+NL*2+f'Please contact {SUPPORT} at {PHONE}.')
        self.assertIn('include any Error Code shown.',new)
        self.assertNotIn('Error Code (X)',new)

    def test_locale_only_changes_display_values(self):
        original=dump({'MSG_V310':Value(9,f'An app failed. (MSG_V310_ID){NL}{NL}For more info, visit {URL}/MSG_V310_ID'),
                       'ASSET':Value(4,f'error/{PHONE}'),'REFERENCE':Value(6,PHONE),'ID':Value(9,'V310')})
        new=load(rewrite(original));before=load(original)
        self.assertEqual(set(new),set(before))
        for key in ('ASSET','REFERENCE','ID'):
            self.assertEqual((new[key].kind,new[key].value),(before[key].kind,before[key].value))
        self.assertIn('Error Code (V310)',new['MSG_V310'].value)
        self.assertEqual(rewrite(rewrite(original)),rewrite(original))

    def test_sd_text_array_and_other_records_retain_resource_identity(self):
        body='<tvml> Network unavailable. (N15) <p/> For more info, visit ${NETWORK_ERRORS_WEBSITE}/N15 </tvml>'
        chunks=[b'\x01\x04'+string('Unrelated label'),b'\x02\x08\x04'+string(body),
                b'\x02\x09\x00\x04\x02'+string(body)+string('Unrelated array label'),
                b'\x02\x0a'+natural(119)+natural(3)+b'\x60\x01x']
        original=bytes.fromhex('0abf0001')+natural(len(chunks))+b''.join(chunks)
        new=rewrite_sd(original);a=parse(original)['records'];b=parse(new)['records']
        self.assertEqual(len(a),len(b))
        for x,y in zip(a,b):
            self.assertEqual([x[k] for k in ('resource_id','contract_index','type_id')],
                             [y[k] for k in ('resource_id','contract_index','type_id')])
        self.assertEqual(a[0]['value'],b[0]['value'])
        self.assertEqual(original[a[3]['offset']:a[3]['offset']+a[3]['size']],
                         new[b[3]['offset']:b[3]['offset']+b[3]['size']])
        self.assertIn('Error Code (N15)',b[1]['value'])
        self.assertEqual(b[2]['value']['items'][1],'Unrelated array label')
        self.assertEqual(rewrite_sd(new),new)

    def test_prepare_composes_latest_overlay_and_preserves_firmware(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);firmware=root/'firmware';session=root/'session';session.mkdir()
            relative=Path('tvlib/locale')/LOCALES[0]/'com.tivo.encore.queryerror.ResQueryError.val'
            source=firmware/relative;source.parent.mkdir(parents=True)
            original=dump({'QUERY_ERROR_OVERLAY_BODY_TEXT':Value(9,'Unexpected problem. (C501)'+NL*2+f'Please contact {SUPPORT} at {PHONE}.'),
                           'ONEPASS':Value(9,'OnePass')})
            source.write_bytes(original)
            first=session/'first.val';first.write_bytes(original)
            values=load(original);values['ONEPASS'].value='Series Link+'
            latest=session/'latest.val';latest.write_bytes(dump(values))
            guest='/'+relative.as_posix()
            binds=prepare(session,firmware,[(first,guest),(latest,guest)])
            self.assertEqual(len(binds),1);target,bound=binds[0]
            self.assertEqual(bound,guest);self.assertEqual(target.parent,session)
            self.assertEqual(load(target.read_bytes())['ONEPASS'].value,'Series Link+')
            self.assertEqual(source.read_bytes(),original)
            self.assertEqual(prepare(session,firmware,binds),[])

    def test_actual_firmware_error_coverage_and_unrelated_copy(self):
        firmware=Path(os.environ.get('OPENTE3_TEST_FIRMWARE',PROJECT/'research/extracted/root'))
        self.assertTrue(firmware.is_dir(),'Set OPENTE3_TEST_FIRMWARE to original firmware')
        for locale in LOCALES:
            changed=0
            for source in (firmware/'tvlib/locale'/locale).glob('*.val'):
                original=source.read_bytes()
                try:updated=rewrite(original);before=load(original);after=load(updated)
                except (ValueError,IndexError,UnicodeError):continue
                self.assertEqual(set(before),set(after))
                changed+=sum(before[key].value!=after[key].value for key in before)
                for key in ('MSG_M307_BODY','MSG_M308_BODY','MSG_M309_BODY','BODY_DISABLED_SERVICE','RECORDING_AND_STREAMING_RECORDINGS_BODY_TEXT'):
                    if key in before:self.assertEqual(before[key].value,after[key].value)
                if source.name.endswith('ResQueryError.val'):
                    self.assertIn('Error Code (C501)',after['QUERY_ERROR_OVERLAY_BODY_TEXT'].value)
            self.assertGreaterEqual(changed,200)
        for name in ('ServiceConnectionNetworkErrorMessages.brf','TvSetupTivoDvrHelp.brf'):
            source=next((firmware/SD_ROOT).rglob(name));original=source.read_bytes();updated=rewrite_sd(original)
            self.assertNotEqual(updated,original)
            self.assertEqual(len(parse(updated)['records']),len(parse(original)['records']))
            self.assertEqual(rewrite_sd(updated),updated)

if __name__=='__main__':unittest.main()
