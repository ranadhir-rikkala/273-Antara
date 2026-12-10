import type { ComponentType } from "react";
import type { LucideIcon } from "lucide-react";
import type { Identity } from "@/lib/api";
import type { DirectoryView, Org, Person } from "./model";
import { managesFor } from "./model";

export type ProfileTab = "overview" | "access";

export type ActionContext = {
  viewer: Identity | null;
  org: Org;
  directory: DirectoryView;
  openProfile: (id: string, tab?: ProfileTab) => void;
  showTeam: (id: string) => void;
};

export type PersonAction = {
  key: string;
  label: string | ((person: Person, context: ActionContext) => string);
  icon: LucideIcon;
  tone?: "danger";
  when: (person: Person, context: ActionContext) => boolean;
  dialog?: ComponentType<{ person: Person; directory: DirectoryView; onClose: () => void }>;
  run?: (person: Person, context: ActionContext) => void;
};

export type PeopleExtension = {
  key: string;
  toolbar?: ComponentType<{ directory: DirectoryView }>;
  actions?: PersonAction[];
};

const OVERSEERS = ["security-leads", "auditors", "executives", "service-desk"];

export function viewerIs(context: ActionContext, ...groups: string[]) {
  return groups.some((group) => context.viewer?.groups.includes(group));
}

export function isSelf(person: Person, context: ActionContext) {
  return person.user_id === context.viewer?.user;
}

export function manages(person: Person, context: ActionContext) {
  return !!context.viewer && managesFor(context.org, context.viewer.user, person.user_id);
}

export function canSeeAccess(person: Person, context: ActionContext) {
  return isSelf(person, context) || manages(person, context) || viewerIs(context, ...OVERSEERS);
}

export function canAskFor(person: Person, context: ActionContext) {
  if (isSelf(person, context)) return !context.viewer?.groups.includes("contractors");
  return viewerIs(context, "service-desk", "security-leads") || manages(person, context);
}

export function labelOf(action: PersonAction, person: Person, context: ActionContext) {
  return typeof action.label === "function" ? action.label(person, context) : action.label;
}
