import { useEffect, useState } from "react";
import {
  api,
  type Floor,
  type KnowledgeBase,
  type Room,
  type RoomInput,
} from "../lib/api";
import { useI18n } from "../lib/i18n";
import {
  BasicsFields,
  BehaviourFields,
  KbFields,
  StrategyFields,
} from "./RoomFields";
import { Modal, useToast } from "./ui";

export const EMPTY_ROOM: RoomInput = {
  name: "",
  description: "",
  strategy: "manager",
  config: {},
  limits: {},
  approvals_enabled: true,
  kb_ids: [],
};

/** A new room: the essentials; everything else is on the room's settings page afterwards. */
export default function RoomEditor({
  defaultFloor,
  onClose,
  onSaved,
}: {
  /** Floor of a new room (e.g. created from that floor on the Rooms page). */
  defaultFloor?: string | null;
  onClose: () => void;
  onSaved: (r: Room) => void;
}) {
  const { t } = useI18n();
  const toast = useToast();
  const [draft, setDraft] = useState<RoomInput>(() => ({
    ...EMPTY_ROOM,
    floor_id: defaultFloor ?? null,
  }));
  const [kbs, setKbs] = useState<KnowledgeBase[]>([]);
  const [rooms, setRooms] = useState<Room[]>([]);
  const [floors, setFloors] = useState<Floor[]>([]);
  useEffect(() => {
    api.floors
      .list()
      .then(setFloors)
      .catch(() => {});
    api.kb
      .list()
      .then(setKbs)
      .catch(() => {});
    api.rooms
      .list()
      .then(setRooms)
      .catch(() => {});
  }, []);
  const set = (p: Partial<RoomInput>) => setDraft((d) => ({ ...d, ...p }));
  const save = async () => {
    try {
      onSaved(await api.rooms.create(draft));
    } catch (e) {
      toast.error(e);
    }
  };
  return (
    <Modal
      wide
      title={t("roomEditor.titleNew")}
      onClose={onClose}
      footer={
        <>
          <button onClick={onClose}>{t("common.cancel")}</button>
          <button
            className="primary"
            onClick={save}
            disabled={!draft.name.trim()}
          >
            {t("common.create")}
          </button>
        </>
      }
    >
      <div className="stack">
        <BasicsFields
          draft={draft}
          set={set}
          room={null}
          rooms={rooms}
          floors={floors}
        />
        <StrategyFields draft={draft} set={set} room={null} />
        <KbFields draft={draft} set={set} kbs={kbs} />
        <BehaviourFields draft={draft} set={set} />
        <p className="field-hint">{t("roomEditor.moreAfterCreate")}</p>
      </div>
    </Modal>
  );
}
