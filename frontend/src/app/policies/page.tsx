"use client";

import { useCallback, useEffect, useState } from "react";
import { PolicyCompilerStudio } from "@/components/policies/PolicyCompilerStudio";
import { api } from "@/lib/api";
import type { PolicyItem } from "@/lib/types";

export default function PoliciesPage() {
  const [policies, setPolicies] = useState<PolicyItem[]>([]);

  const load = useCallback(async () => {
    try {
      const res = await api.listPolicies();
      setPolicies(res.policies);
    } catch {
      // ignore
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const handlePolicyToggled = (updated: PolicyItem) => {
    setPolicies((prev) =>
      prev.map((item) => (item.id === updated.id ? updated : item))
    );
  };

  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-lg font-semibold tracking-tight text-slate-900">
          Natural-Language Policy Engine Studio
        </h1>
        <p className="mt-0.5 text-xs text-slate-500">
          Author permissive or stricter rules in plain English and re-evaluate all active cases bidirectionally (manual overrides &amp; critical fraud holds remain protected).
        </p>
      </div>
      <PolicyCompilerStudio
        policies={policies}
        onChanged={() => void load()}
        onPolicyUpdated={handlePolicyToggled}
      />
    </div>
  );
}
