import { useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router";
import * as api from "../api";
import { useStrings } from "../i18n";
import { ChannelSetup, type ChannelRow, type ChannelsPayload } from "./AssistantPage";

export function ChannelGuidePage() {
  const { channelId } = useParams();
  const nav = useNavigate();
  const S = useStrings();
  const [channels, setChannels] = useState<ChannelRow[] | null>(null);
  const [error, setError] = useState(false);
  useEffect(() => {
    let active = true;
    void api.fetchChannels().then(({ ok, data }) => {
      if (!active) return;
      if (ok && data) setChannels((data as ChannelsPayload).catalog);
      else setError(true);
    });
    return () => { active = false; };
  }, []);
  const channel = channels?.find(item => item.id === channelId);
  const copy = channel ? S.assistant.channels[channel.id as keyof typeof S.assistant.channels] : null;
  return <main className="main">
    <header className="topbar"><h3 className="page-title">{copy ? `${copy.title} · ${S.assistant.guide}` : S.assistant.guide}</h3>
      <button className="dp-btn" onClick={() => nav("/assistant")}>{S.assistant.backToChannels}</button></header>
    <div className="page-body asst-body"><article className="asst-guide-page">
      {error ? <p className="project-error" role="alert">{S.settings.readFailed}</p> : !channels ? <p>{S.common.loading}</p>
        : channel ? <ChannelSetup ch={channel} /> : <p role="alert">{S.assistant.unknownChannel}</p>}
    </article></div>
  </main>;
}
