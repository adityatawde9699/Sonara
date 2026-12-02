import type { FC } from "react";
import { remoteHost } from "../lib/providerReach";
import type { LlmConfig } from "../lib/tauri";

/** Where a question, and the passages sent with it, go. */
export const ProviderReach: FC<{ config: LlmConfig }> = ({ config }) => {
  const remote = remoteHost(config);
  return remote ? (
    <p className="assistant-reach is-remote">
      Passages from this document are sent to <strong>{remote}</strong> with each question.
    </p>
  ) : (
    <p className="assistant-reach">Answered on this device.</p>
  );
};
