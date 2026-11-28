import { Thread } from "@/components/assistant-ui/elements/thread.aui";
import { AntaraAssistantMessage } from "@/chat/assistant-message";
import { AntaraEmptyFooter, AntaraWelcome, ComposerModel, ComposerScope } from "@/chat/welcome";

const components = {
  AssistantMessage: AntaraAssistantMessage,
  Welcome: AntaraWelcome,
  EmptyFooter: AntaraEmptyFooter,
  ComposerExtra: ComposerScope,
  ComposerEnd: ComposerModel,
};

/** The chat. Its runtime and the chat list live in the app shell (App.tsx). */
export function AssistantPage() {
  return (
    <div className="h-full pt-6">
      <Thread components={components} />
    </div>
  );
}
