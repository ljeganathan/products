from app.models.ai import AiRequest  # noqa: F401
from app.models.foundation import (  # noqa: F401  (import for Alembic metadata discovery)
    AuditLog,
    AuthSession,
    Family,
    FamilyAccess,
    FamilyAccessMember,
    FamilyMember,
    User,
)
from app.models.goals import (  # noqa: F401
    AllocationPending,
    AllocationPolicy,
    GeneralAllocation,
    GoalAllocation,
    GoalAllocationHistory,
    GoalContribution,
    GoalMember,
    GoalTarget,
    HoldingSplitRule,
    InvestmentGoal,
)
from app.models.ledger import (  # noqa: F401
    Amc,
    CasReportedHolding,
    ClassificationRule,
    Folio,
    Holding,
    ImportBatch,
    ImportRow,
    InvestmentSource,
    MutualFundScheme,
    Platform,
    PlatformArn,
    ReconciliationItem,
    ReconciliationRun,
    SchemeAlias,
    Transaction,
    TransactionLink,
)
from app.models.market import NavHistory, NavUpdateLog  # noqa: F401
from app.models.projections import FixedDeposit, GoalProjection, TaxRule  # noqa: F401
from app.models.sip import SipSchedule  # noqa: F401
