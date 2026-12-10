import { ArrowRightLeftIcon, HistoryIcon, UserMinusIcon } from "lucide-react";
import { type ActionContext, isSelf, manages, type PeopleExtension, viewerIs } from "@/components/org/actions";
import type { Person } from "@/components/org/model";
import { MoveDialog, OffboardDialog } from "./lifecycle-dialog";
import { TimelineDialog } from "./timeline";
import { LifecycleToolbar } from "./toolbar";

const ADMINS = ["people-ops", "security-leads"];

function mayManage(person: Person, context: ActionContext) {
  if (isSelf(person, context) || !person.active) return false;
  return viewerIs(context, ...ADMINS) || (viewerIs(context, "managers") && manages(person, context));
}

function maySee(person: Person, context: ActionContext) {
  return isSelf(person, context) || manages(person, context) || viewerIs(context, ...ADMINS);
}

export const LIFECYCLE: PeopleExtension = {
  key: "lifecycle",
  toolbar: LifecycleToolbar,
  actions: [
    { key: "lifecycle-move", label: "Move to a new role", icon: ArrowRightLeftIcon, when: mayManage, dialog: MoveDialog },
    { key: "lifecycle-history", label: "Lifecycle history", icon: HistoryIcon, when: maySee, dialog: TimelineDialog },
    { key: "lifecycle-offboard", label: (person) => `Offboard ${person.display_name.split(" ")[0]}`, icon: UserMinusIcon, tone: "danger", when: mayManage, dialog: OffboardDialog },
  ],
};
