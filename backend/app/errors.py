from datetime import datetime


class PracticeError(Exception):
    def __init__(self, code: str, status: int = 409, retry_at: datetime | None = None):
        self.code = code
        self.status = status
        self.retry_at = retry_at
        super().__init__(code)


MESSAGES = {
    "sign_in": "Sign in to continue.",
    "auth_unavailable": "Sign-in verification is temporarily unavailable. Try again shortly.",
    "not_found": "That question or attempt could not be found.",
    "invalid_request": "Check the information you entered and try again.",
    "invalid_audio": "Choose a playable audio file in WebM, M4A, MP3, WAV, Ogg, or FLAC.",
    "audio_size": "Recordings must be 10 MB or smaller.",
    "audio_duration": "Recordings must be three minutes or shorter.",
    "silent_audio": "No clear speech was found. Try recording again or upload another file.",
    "audio_expired": "The saved audio has expired. Record or upload another answer.",
    "upload_failed": "Your recording could not be saved. Try uploading it again.",
    "submission_conflict": "This submission key was already used for a different answer.",
    "daily_recordings": "You’ve used today’s recording allowance.",
    "daily_evaluations": "You’ve used today’s feedback allowance.",
    "too_many_requests": "Too many requests in a short time. Try again shortly.",
    "queue_full": "The practice queue is full. Try again shortly.",
    "shared_limit": "The shared AI allowance is temporarily used up.",
    "provider_limit": "Groq has paused this step because its shared limit was reached.",
    "model_unavailable": "This AI model is temporarily unavailable.",
    "provider_timeout": "The AI request timed out. Try this step again.",
    "provider_error": "The AI service could not finish this step. Try again shortly.",
    "invalid_feedback": "The feedback could not be validated. Your transcript is saved.",
    "interrupted": "Processing was interrupted. Try this step again.",
    "busy": "Wait for the current step to finish.",
    "transcript_required": "Review and save a transcript before requesting feedback.",
    "revision_changed": "The transcript changed. Review the latest version before requesting feedback.",
    "transcript_size": "Shorten the transcript to 3,200 UTF-8 bytes before saving.",
}


def error_details(code: str, retry_at: datetime | None = None) -> dict:
    return {"code": code, "message": MESSAGES[code], "retry_at": retry_at}
