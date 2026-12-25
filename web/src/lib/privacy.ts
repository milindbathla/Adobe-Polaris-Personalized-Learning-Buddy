import { notify } from "@/components/ui/toast";
import { storedChoice } from "@/features/settings/use-stored-choice";

/** Settings > Privacy control, checked where the app would use the microphone or a file. Both are on until turned off. */
export const micAllowed = () => storedChoice("microphone", "on") === "on";

/** False, with a message, when the student turned file access off. */
export function filesAllowed() {
  if (storedChoice("file-access", "on") === "on") return true;
  notify("File access is off. Turn it on in Settings > Privacy control.");
  return false;
}
