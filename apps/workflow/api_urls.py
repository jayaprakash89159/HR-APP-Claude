from django.urls import path
from apps.workflow.views import (
    ApprovalDelegationAPIView, ApprovalWorkflowAPIView, ApprovalWorkflowDecisionAPIView,
    GovernanceRuleAPIView, MyApproversAPIView, SwipeRequestAPIView, SwipeRequestDecisionAPIView,
)

urlpatterns = [
    path('my-approvers/', MyApproversAPIView.as_view(), name='my_approvers'),
    path('swipe-requests/', SwipeRequestAPIView.as_view(), name='swipe_requests'),
    path('swipe-requests/<uuid:pk>/decision/', SwipeRequestDecisionAPIView.as_view(), name='swipe_request_decision'),
    path('governance/rules/', GovernanceRuleAPIView.as_view(), name='governance_rules'),
    path('governance/delegations/', ApprovalDelegationAPIView.as_view(), name='approval_delegations'),
    path('requests/', ApprovalWorkflowAPIView.as_view(), name='approval_requests'),
    path('requests/<uuid:pk>/decision/', ApprovalWorkflowDecisionAPIView.as_view(), name='approval_request_decision'),
]
