"""Pin future calls to the pitch-only schema; never change saved call/schedule snapshots."""
import argparse
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from sqlalchemy import select
from app.db.session import init_db,SessionLocal
from app.models.recruitment import RecruitmentCampaign,RecruitmentCall
from app.services.recruitment_service import prepare_assistant
from app.integrations.teleexpert_client import TeleExpertClient


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--company-id',required=True)
    args=parser.parse_args()
    init_db()
    with SessionLocal() as db:
        campaigns=db.scalars(select(RecruitmentCampaign).where(RecruitmentCampaign.company_id==args.company_id,
            RecruitmentCampaign.archived.is_(False))).all()
        if db.scalar(select(RecruitmentCall.request_id).where(RecruitmentCall.campaign_id.in_([c.campaign_id for c in campaigns]),
            RecruitmentCall.active_lead_id.is_not(None))):
            raise SystemExit('Wait for outstanding calls before upgrading assistants.')
        client=TeleExpertClient()
        try:
            for campaign in campaigns:
                if campaign.config.get('purpose','recruitment')!='recruitment': continue
                prepare_assistant(db,campaign.campaign_id,client,refresh_contract=True)
                print('Upgraded future analysis contract:',campaign.campaign_id)
        finally: client.http_client.close()


if __name__=='__main__': main()
