import { PasswordChangeForm } from "../components/PasswordChangeForm";
import { usePageTitle } from "../lib/usePageTitle";

/** Learner settings: password change is the only self-service control. */
export function LearnerSettingsPage() {
  usePageTitle("Settings");
  return (
    <div className="space-y-8">
      <PasswordChangeForm />
    </div>
  );
}
