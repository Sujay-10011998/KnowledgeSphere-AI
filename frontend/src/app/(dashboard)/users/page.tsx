"use client";

import { Users } from "lucide-react";
import { useAuthStore } from "@/stores/auth";
import { MembersPanel } from "@/components/organization/organization-panels";
import { PageHeader } from "@/components/ui/page-header";

export default function UsersPage() {
  const user = useAuthStore((state) => state.user);
  const canManage = user?.organization_id != null && (user.role === "ADMIN" || user.role === "MANAGER");
  return (
    <div className="page-shell">
      <PageHeader icon={Users} eyebrow="Management" title="Users" description="Manage organization access, roles and sign-in." />
      {canManage ? (
        <MembersPanel />
      ) : (
        <div className="surface-card empty-state">
          <div className="empty-state-icon"><Users className="h-6 w-6" /></div>
          <p className="font-medium">Managers only</p>
          <p className="muted mt-1 max-w-md">
            {user?.organization_id == null
              ? "You're not part of an organization yet. Create one in Settings → Organization."
              : "Ask an organization administrator or manager to change roles or access."}
          </p>
        </div>
      )}
    </div>
  );
}
