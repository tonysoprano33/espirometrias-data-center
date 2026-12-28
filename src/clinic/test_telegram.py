from datetime import date, time
from io import BytesIO
import json
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from .models import (
    Attachment,
    AttachmentKind,
    CoverageType,
    Encounter,
    EncounterEvent,
    EncounterEventType,
    EncounterStatus,
    Patient,
    SpirometryResult,
    StudyType,
    TelegramDispatchStatus,
    TelegramDispatchTrigger,
    TelegramLink,
    TelegramResultDispatch,
)
from .telegram_bot import (
    auto_send_result_to_telegram,
    build_mixed_keyboard,
    build_result_keyboard,
    send_result_to_telegram,
)
from .views.common import get_result_code_from_encounter


def grant_clinic_permissions(user, *codenames):
    user.user_permissions.add(
        *Permission.objects.filter(codename__in=codenames, content_type__app_label="clinic")
    )


def make_png_upload(name="estudio.png"):
    stream = BytesIO()
    Image.new("RGB", (12, 12), color=(245, 250, 252)).save(stream, format="PNG")
    return SimpleUploadedFile(name, stream.getvalue(), content_type="image/png")


class TelegramResultFlowTests(TestCase):
    def setUp(self):
        self.doctor = get_user_model().objects.create_user(username="tg-doctor", password="secret123")
        grant_clinic_permissions(self.doctor, "review_medically")
        self.patient = Patient.objects.create(full_name="PEREZ, JUAN CARLOS", dni="30111222")
        self.encounter = Encounter.objects.create(
            patient=self.patient,
            encounter_date=date(2026, 12, 28),
            encounter_time=time(9, 30),
            study_type=StudyType.CICLOMETRIA,
            coverage_type=CoverageType.PARTICULAR,
            status=EncounterStatus.PENDIENTE,
            created_by=self.doctor,
            updated_by=self.doctor,
        )

    def _add_attachment(self, encounter=None):
        encounter = encounter or self.encounter
        attachment = Attachment(
            encounter=encounter,
            file_kind=AttachmentKind.FOTO_RESULTADO,
            original_name="estudio.png",
            mime_type="image/png",
            uploaded_by=self.doctor,
        )
        attachment.file.save("estudio.png", make_png_upload(), save=True)
        return attachment

    @override_settings(
        TELEGRAM_BOT_TOKEN="123:TEST",
        TELEGRAM_WEBHOOK_SECRET="secret",
        TELEGRAM_BOT_USERNAME="espiro_bot",
    )
    def test_settings_generates_code_and_webhook_links_doctor(self):
        self.client.force_login(self.doctor)
        response = self.client.get(reverse("clinic:telegram_settings"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Telegram del medico")

        response = self.client.post(reverse("clinic:telegram_settings"), {"action": "generate_code"})
        self.assertRedirects(response, reverse("clinic:telegram_settings"))
        link = TelegramLink.objects.get(user=self.doctor)
        self.assertTrue(link.link_code)
        self.assertFalse(link.is_linked)

        page = self.client.get(reverse("clinic:telegram_settings"))
        self.assertContains(page, link.link_code)
        self.assertContains(page, f"https://t.me/espiro_bot?start={link.link_code}")

        with patch("clinic.telegram_bot.telegram_api_call", return_value={"message_id": 1}) as api:
            response = self.client.post(
                reverse("clinic:telegram_webhook"),
                data=json.dumps(
                    {
                        "update_id": 1,
                        "message": {
                            "chat": {"id": 555001, "type": "private"},
                            "from": {"id": 555001, "username": "drperez", "first_name": "Juan"},
                            "text": f"/start {link.link_code}",
                        },
                    }
                ),
                content_type="application/json",
                HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN="secret",
            )

        self.assertEqual(response.status_code, 200)
        link.refresh_from_db()
        self.assertEqual(link.chat_id, 555001)
        self.assertIsNotNone(link.linked_at)
        self.assertEqual(link.link_code, "")
        self.assertEqual(link.telegram_username, "drperez")
        api.assert_called_once()
        self.assertEqual(api.call_args.args[0], "sendMessage")
        self.assertIn("quedo vinculado", api.call_args.kwargs["payload"]["text"])

    def _post_message_update(self, chat_id, text):
        return self.client.post(
            reverse("clinic:telegram_webhook"),
            data=json.dumps(
                {
                    "update_id": 10,
                    "message": {
                        "chat": {"id": chat_id, "type": "private"},
                        "from": {"id": chat_id, "username": "drperez", "first_name": "Juan"},
                        "text": text,
                    },
                }
            ),
            content_type="application/json",
            HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN="secret",
        )

    @override_settings(TELEGRAM_BOT_TOKEN="123:TEST", TELEGRAM_WEBHOOK_SECRET="secret")
    def test_linked_chat_does_not_receive_linking_instructions(self):
        TelegramLink.objects.create(user=self.doctor, chat_id=555002, linked_at=timezone.now())

        for text in ("/start", "hola", "/ayuda"):
            with patch("clinic.telegram_bot.telegram_api_call", return_value={"message_id": 1}) as api:
                response = self._post_message_update(555002, text)

            self.assertEqual(response.status_code, 200)
            reply = api.call_args.kwargs["payload"]["text"]
            self.assertIn("ya esta vinculado", reply)
            self.assertIn("/disconnect", reply)
            self.assertNotIn("Para vincular tu cuenta", reply)

    @override_settings(TELEGRAM_BOT_TOKEN="123:TEST", TELEGRAM_WEBHOOK_SECRET="secret")
    def test_disconnect_command_unlinks_and_then_sends_linking_instructions(self):
        link = TelegramLink.objects.create(
            user=self.doctor,
            chat_id=555003,
            linked_at=timezone.now(),
            telegram_username="drperez",
        )

        with patch("clinic.telegram_bot.telegram_api_call", return_value={"message_id": 1}) as api:
            response = self._post_message_update(555003, "/disconnect")

        self.assertEqual(response.status_code, 200)
        link.refresh_from_db()
        self.assertIsNone(link.chat_id)
        self.assertIsNone(link.linked_at)
        self.assertEqual(link.telegram_username, "")
        reply = api.call_args.kwargs["payload"]["text"]
        self.assertIn("quedo desvinculado", reply)

        with patch("clinic.telegram_bot.telegram_api_call", return_value={"message_id": 1}) as api:
            response = self._post_message_update(555003, "/start")

        self.assertEqual(response.status_code, 200)
        reply = api.call_args.kwargs["payload"]["text"]
        self.assertIn("Para vincular tu cuenta de medico", reply)

    @override_settings(TELEGRAM_BOT_TOKEN="123:TEST", TELEGRAM_WEBHOOK_SECRET="secret")
    def test_webhook_rejects_wrong_secret(self):
        response = self.client.post(
            reverse("clinic:telegram_webhook"),
            data="{}",
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 403)

        with override_settings(TELEGRAM_WEBHOOK_SECRET=""):
            missing_secret = self.client.post(
                reverse("clinic:telegram_webhook"),
                data="{}",
                content_type="application/json",
            )
        self.assertEqual(missing_secret.status_code, 503)

        with patch("clinic.views.telegram.process_telegram_update") as process:
            response = self.client.post(
                reverse("clinic:telegram_webhook"),
                data="{}",
                content_type="application/json",
                HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN="secret",
            )
        self.assertEqual(response.status_code, 200)
        process.assert_called_once_with({})

    @override_settings(TELEGRAM_BOT_TOKEN="123:TEST", TELEGRAM_WEBHOOK_SECRET="secret")
    def test_callback_saves_result_and_web_shows_it(self):
        self._add_attachment()
        TelegramLink.objects.create(user=self.doctor, chat_id=777001, linked_at=timezone.now())
        payload = {
            "update_id": 2,
            "callback_query": {
                "id": "cb-1",
                "data": f"r:{self.encounter.pk}:RLOM",
                "message": {"message_id": 88, "chat": {"id": 777001, "type": "private"}},
            },
        }
        with patch("clinic.telegram_bot.telegram_api_call", return_value=True) as api:
            response = self.client.post(
                reverse("clinic:telegram_webhook"),
                data=json.dumps(payload),
                content_type="application/json",
                HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN="secret",
            )

        self.assertEqual(response.status_code, 200)
        self.encounter.refresh_from_db()
        self.assertEqual(self.encounter.status, EncounterStatus.REVISADA)
        self.assertTrue(self.encounter.attended)
        self.assertEqual(self.encounter.validated_by, self.doctor)
        self.assertIsNotNone(self.encounter.validated_at)
        self.assertEqual(get_result_code_from_encounter(self.encounter), "RLOM")
        result = SpirometryResult.objects.get(encounter=self.encounter)
        self.assertEqual(result.respiratory_pattern, "Mixto")
        self.assertEqual(result.restriction_grade, "Leve")
        self.assertEqual(result.obstruction_grade, "Moderada")
        self.assertTrue(
            EncounterEvent.objects.filter(
                encounter=self.encounter,
                event_type=EncounterEventType.REVIEW,
                details__contains="RLOM",
            ).exists()
        )

        methods = [call.args[0] for call in api.call_args_list]
        self.assertIn("answerCallbackQuery", methods)
        self.assertIn("editMessageCaption", methods)
        answer_call = next(
            call for call in api.call_args_list if call.args[0] == "answerCallbackQuery"
        )
        self.assertIn("RLOM", answer_call.kwargs["payload"]["text"])
        edit_call = next(
            call for call in api.call_args_list if call.args[0] == "editMessageCaption"
        )
        saved_buttons = [
            button
            for row in edit_call.kwargs["payload"]["reply_markup"]["inline_keyboard"]
            for button in row
        ]
        self.assertEqual(len(saved_buttons), 1)
        self.assertEqual(saved_buttons[0]["text"], "Volver a dar resultado")
        self.assertEqual(saved_buttons[0]["callback_data"], f"e:{self.encounter.pk}")

        self.client.force_login(self.doctor)
        page = self.client.get(reverse("clinic:doctor_review_detail", args=[self.encounter.pk]))
        self.assertEqual(page.status_code, 200)
        self.assertEqual(page.context["current_result"], "RLOM")
        self.assertContains(page, 'value="RLOM"')

        queue_response = self.client.get(
            reverse("clinic:doctor_review_queue_state", args=[self.encounter.pk])
        )
        self.assertEqual(queue_response.status_code, 200)
        self.assertEqual(queue_response.json()["current_result_code"], "RLOM")
        self.assertFalse(queue_response.json()["current_is_pending"])

    @override_settings(TELEGRAM_BOT_TOKEN="123:TEST", TELEGRAM_WEBHOOK_SECRET="secret")
    def test_callback_can_reopen_result_selector_and_change_result(self):
        self._add_attachment()
        TelegramLink.objects.create(user=self.doctor, chat_id=777005, linked_at=timezone.now())

        def post_callback(callback_id, data):
            return self.client.post(
                reverse("clinic:telegram_webhook"),
                data=json.dumps(
                    {
                        "update_id": 20,
                        "callback_query": {
                            "id": callback_id,
                            "data": data,
                            "message": {
                                "message_id": 91,
                                "chat": {"id": 777005, "type": "private"},
                            },
                        },
                    }
                ),
                content_type="application/json",
                HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN="secret",
            )

        with patch("clinic.telegram_bot.telegram_api_call", return_value=True):
            post_callback("cb-first", f"r:{self.encounter.pk}:N")
        self.encounter.refresh_from_db()
        self.assertEqual(get_result_code_from_encounter(self.encounter), "N")

        with patch("clinic.telegram_bot.telegram_api_call", return_value=True) as api:
            response = post_callback("cb-reopen", f"e:{self.encounter.pk}")

        self.assertEqual(response.status_code, 200)
        edit_call = next(
            call for call in api.call_args_list if call.args[0] == "editMessageCaption"
        )
        self.assertIn("Elegi el nuevo resultado", edit_call.kwargs["payload"]["caption"])
        buttons = [
            button
            for row in edit_call.kwargs["payload"]["reply_markup"]["inline_keyboard"]
            for button in row
        ]
        codes = {
            button["callback_data"].split(":")[-1]
            for button in buttons
            if button["callback_data"].startswith(f"r:{self.encounter.pk}:")
        }
        self.assertTrue({"N", "OL", "OM", "OMS", "OS", "RL", "RM", "RMS", "RS"}.issubset(codes))

        with patch("clinic.telegram_bot.telegram_api_call", return_value=True):
            post_callback("cb-second", f"r:{self.encounter.pk}:RMS")
        self.encounter.refresh_from_db()
        self.assertEqual(get_result_code_from_encounter(self.encounter), "RMS")
        result = SpirometryResult.objects.get(encounter=self.encounter)
        self.assertEqual(result.respiratory_pattern, "Restrictivo")
        self.assertEqual(result.restriction_grade, "Moderadamente severa")

    @override_settings(TELEGRAM_BOT_TOKEN="123:TEST", TELEGRAM_WEBHOOK_SECRET="secret")
    def test_callback_requires_linked_doctor_with_permission(self):
        self._add_attachment()
        payload = {
            "update_id": 3,
            "callback_query": {
                "id": "cb-2",
                "data": f"r:{self.encounter.pk}:OL",
                "message": {"message_id": 90, "chat": {"id": 999999, "type": "private"}},
            },
        }
        with patch("clinic.telegram_bot.telegram_api_call", return_value=True) as api:
            response = self.client.post(
                reverse("clinic:telegram_webhook"),
                data=json.dumps(payload),
                content_type="application/json",
                HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN="secret",
            )
        self.assertEqual(response.status_code, 200)
        self.encounter.refresh_from_db()
        self.assertEqual(self.encounter.status, EncounterStatus.PENDIENTE)
        self.assertFalse(SpirometryResult.objects.filter(encounter=self.encounter).exists())
        self.assertTrue(any(call.args[0] == "answerCallbackQuery" for call in api.call_args_list))

        user_without_permission = get_user_model().objects.create_user(username="tg-no-perm", password="x")
        TelegramLink.objects.create(
            user=user_without_permission,
            chat_id=999998,
            linked_at=timezone.now(),
        )
        payload["callback_query"]["id"] = "cb-3"
        payload["callback_query"]["message"]["chat"]["id"] = 999998
        with patch("clinic.telegram_bot.telegram_api_call", return_value=True):
            self.client.post(
                reverse("clinic:telegram_webhook"),
                data=json.dumps(payload),
                content_type="application/json",
                HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN="secret",
            )
        self.encounter.refresh_from_db()
        self.assertEqual(self.encounter.status, EncounterStatus.PENDIENTE)
        self.assertFalse(SpirometryResult.objects.filter(encounter=self.encounter).exists())

    @override_settings(TELEGRAM_BOT_TOKEN="123:TEST")
    def test_manual_send_posts_result_with_codes_and_caption(self):
        self._add_attachment()
        TelegramLink.objects.create(user=self.doctor, chat_id=888001, linked_at=timezone.now())
        self.client.force_login(self.doctor)

        with patch("clinic.telegram_bot.telegram_api_call", return_value={"message_id": 99}) as api:
            response = self.client.post(
                reverse("clinic:doctor_review_send_telegram", args=[self.encounter.pk])
            )

        self.assertRedirects(response, reverse("clinic:doctor_review_detail", args=[self.encounter.pk]))
        api.assert_called_once()
        self.assertEqual(api.call_args.args[0], "sendPhoto")
        payload = api.call_args.kwargs["payload"]
        files = api.call_args.kwargs["files"]
        self.assertEqual(payload["chat_id"], 888001)
        self.assertIn("PEREZ, JUAN CARLOS", payload["caption"])
        self.assertIn("30.111.222", payload["caption"])
        buttons = [button for row in payload["reply_markup"]["inline_keyboard"] for button in row]
        codes = {
            button["callback_data"].split(":")[-1]
            for button in buttons
            if button["callback_data"].startswith(f"r:{self.encounter.pk}:")
        }
        self.assertTrue({"N", "OL", "OM", "OMS", "OS", "RL", "RM", "RMS", "RS"}.issubset(codes))
        self.assertTrue(any(button["callback_data"] == f"m:{self.encounter.pk}" for button in buttons))
        self.assertIn("photo", files)
        dispatch = TelegramResultDispatch.objects.get(encounter=self.encounter)
        self.assertEqual(dispatch.status, TelegramDispatchStatus.SENT)
        self.assertEqual(dispatch.trigger, TelegramDispatchTrigger.MANUAL)
        self.assertEqual(dispatch.message_id, 99)
        self.assertTrue(
            EncounterEvent.objects.filter(
                encounter=self.encounter,
                title="Resultado enviado por Telegram",
            ).exists()
        )

    @override_settings(TELEGRAM_BOT_TOKEN="123:TEST")
    def test_auto_send_on_result_upload_and_deduplicates(self):
        grant_clinic_permissions(self.doctor, "manage_agenda")
        TelegramLink.objects.create(
            user=self.doctor,
            chat_id=999001,
            linked_at=timezone.now(),
            auto_send=True,
        )
        self.client.force_login(self.doctor)
        session = self.client.session
        session["clinic_work_mode"] = "espirometrista"
        session.save()

        with (
            patch("clinic.views.common.build_analysis_for_uploaded_result", return_value={}),
            patch("clinic.telegram_bot.telegram_api_call", return_value={"message_id": 101}) as api,
        ):
            response = self.client.post(
                reverse("clinic:doctor_review_upload_api", args=[self.encounter.pk]),
                {"pdf_file": make_png_upload()},
            )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["ok"])
        self.assertEqual(api.call_count, 1)
        dispatch = TelegramResultDispatch.objects.get(encounter=self.encounter)
        self.assertEqual(dispatch.trigger, TelegramDispatchTrigger.AUTO)
        self.assertEqual(dispatch.status, TelegramDispatchStatus.SENT)

        with patch("clinic.telegram_bot.telegram_api_call", return_value={"message_id": 102}) as api:
            result = auto_send_result_to_telegram(self.encounter, actor=self.doctor)
        self.assertTrue(result["ok"])
        self.assertEqual(result["sent"], 0)
        self.assertEqual(result["skipped"], 1)
        api.assert_not_called()
        self.assertEqual(TelegramResultDispatch.objects.filter(encounter=self.encounter).count(), 1)

    @override_settings(TELEGRAM_BOT_TOKEN="123:TEST")
    def test_auto_send_respects_disabled_toggle(self):
        self._add_attachment()
        TelegramLink.objects.create(
            user=self.doctor,
            chat_id=999002,
            linked_at=timezone.now(),
            auto_send=False,
        )
        with patch("clinic.telegram_bot.telegram_api_call") as api:
            result = auto_send_result_to_telegram(self.encounter, actor=self.doctor)
        self.assertTrue(result.get("skipped"))
        api.assert_not_called()
        self.assertEqual(TelegramResultDispatch.objects.count(), 0)

    @override_settings(TELEGRAM_BOT_TOKEN="123:TEST")
    def test_send_without_attachment_reports_error(self):
        TelegramLink.objects.create(user=self.doctor, chat_id=888002, linked_at=timezone.now())
        result = send_result_to_telegram(self.encounter, actor=self.doctor)
        self.assertFalse(result["ok"])
        self.assertIn("No hay un PDF o foto", result["message"])

    def test_mixed_keyboard_lists_all_mixed_codes(self):
        keyboard = build_mixed_keyboard(5)
        codes = [
            button["callback_data"].split(":")[-1]
            for row in keyboard["inline_keyboard"]
            for button in row
            if button["callback_data"].startswith("r:")
        ]
        self.assertEqual(len(codes), 16)
        self.assertIn("RMSOL", codes)
        self.assertIn("RSOS", codes)
        main_keyboard = build_result_keyboard(5)
        self.assertEqual(len(main_keyboard["inline_keyboard"]), 4)

    def test_send_endpoint_requires_medical_permission(self):
        other = get_user_model().objects.create_user(username="tg-no-perm-view", password="x")
        self.client.force_login(other)
        response = self.client.post(
            reverse("clinic:doctor_review_send_telegram", args=[self.encounter.pk])
        )
        self.assertEqual(response.status_code, 403)
