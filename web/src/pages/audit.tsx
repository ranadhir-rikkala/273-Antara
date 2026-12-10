import { ScrollTextIcon } from "lucide-react";
import { AuditTrail } from "@/components/audit/audit-trail";
import { Empty, Page, PageHeader } from "@/components/page";
import { AUDIT_READERS } from "@/lib/audit";
import { useSession } from "@/lib/session";

export const AuditIcon = ScrollTextIcon;

export function AuditPage() {
  const { has } = useSession();
  if (!has(...AUDIT_READERS)) {
    return (
      <Page>
        <PageHeader title="Audit trail" eyebrow="Evidence" />
        <Empty title="Auditors and security leads only" icon={ScrollTextIcon}>Switch to uma or dave to read the audit trail.</Empty>
      </Page>
    );
  }
  return (
    <Page className="max-w-6xl">
      <PageHeader title="Audit trail" eyebrow="Evidence" />
      <AuditTrail intro="Who approved, denied, delegated, reviewed, granted and removed access, and when. Open a row for the full record; export the filtered view as CSV for the auditors' file. Nothing here can be changed." />
    </Page>
  );
}
