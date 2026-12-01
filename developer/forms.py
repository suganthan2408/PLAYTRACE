from django import forms

from admin.models import BugReport, Build, FixSubmission
from user.forms import apply_bootstrap


class InvestigationForm(forms.ModelForm):
    class Meta:
        model = BugReport
        fields = ("investigation_notes",)
        widgets = {"investigation_notes": forms.Textarea(attrs={"rows": 5})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        apply_bootstrap(self)


class FixSubmissionForm(forms.ModelForm):
    version = forms.CharField(max_length=40)
    artifact = forms.FileField(required=False)

    class Meta:
        model = FixSubmission
        fields = ("fix_details", "commit_reference")
        widgets = {"fix_details": forms.Textarea(attrs={"rows": 5})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        apply_bootstrap(self)

    def clean_version(self):
        version = self.cleaned_data["version"].strip()
        if not version:
            raise forms.ValidationError("Enter a version identifier.")
        return version

    def clean_artifact(self):
        artifact = self.cleaned_data.get("artifact")
        if artifact:
            if artifact.size > 100 * 1024 * 1024:
                raise forms.ValidationError("Build artifacts must be 100 MB or smaller.")
            suffix = artifact.name.rsplit(".", 1)[-1].lower() if "." in artifact.name else ""
            if suffix not in {"zip", "7z", "apk", "exe"}:
                raise forms.ValidationError("Upload a ZIP, 7Z, APK, or EXE build artifact.")
            header = artifact.read(8)
            artifact.seek(0)
            if suffix in {"zip", "apk"} and not header.startswith(b"PK"):
                raise forms.ValidationError("The uploaded file is not a valid ZIP/APK archive.")
            if suffix == "exe" and not header.startswith(b"MZ"):
                raise forms.ValidationError("The uploaded file is not a valid Windows executable.")
            if suffix == "7z" and not header.startswith(bytes.fromhex("377abcaf271c")):
                raise forms.ValidationError("The uploaded file is not a valid 7Z archive.")
        return artifact


class StandaloneBuildForm(forms.ModelForm):
    class Meta:
        model = Build
        fields = ("game", "version", "artifact")
