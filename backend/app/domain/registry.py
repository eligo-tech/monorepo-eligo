"""Model registry.

Importing this module imports every domain's ``models`` module, which registers
all ORM tables on ``Base.metadata``. ``database.create_all`` relies on this so
table creation never misses a domain.
"""

from __future__ import annotations

from app.domain.activity import models as activity_models  # noqa: F401
from app.domain.candidates import models as candidate_models  # noqa: F401
from app.domain.companies import models as company_models  # noqa: F401
from app.domain.documents import models as document_models  # noqa: F401
from app.domain.features import models as feature_models  # noqa: F401
from app.domain.followups import models as followup_models  # noqa: F401
from app.domain.hub import models as hub_models  # noqa: F401
from app.domain.interviews import models as interview_models  # noqa: F401
from app.domain.jobs import models as job_models  # noqa: F401
from app.domain.managers import models as manager_models  # noqa: F401
from app.domain.matching import models as matching_models  # noqa: F401
from app.domain.notices import models as notice_models  # noqa: F401
from app.domain.pipeline import models as pipeline_models  # noqa: F401
from app.domain.presentation import models as presentation_models  # noqa: F401
from app.domain.tenantsources import models as tenantsources_models  # noqa: F401
from app.domain.projects import models as project_models  # noqa: F401
from app.domain.proposals import models as proposal_models  # noqa: F401
from app.domain.erasure import models as erasure_models  # noqa: F401
from app.domain.searches import models as saved_search_models  # noqa: F401
from app.domain.subscriptions import models as subscription_models  # noqa: F401
from app.domain.tenants import models as tenant_models  # noqa: F401
from app.domain.verification import models as verification_models  # noqa: F401