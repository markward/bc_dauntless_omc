#!/usr/bin/env bash
# Publish the zip as the release for this version, or leave things as they are.
# Never moves or deletes a tag.
set -euo pipefail

repo="repos/$GITHUB_REPOSITORY"

fail() {
  echo "::error::$1"
  exit 1
}

# shellcheck disable=SC2153 # set by action.yml, not a misspelling
default_branch=$DEFAULT_BRANCH
# Some events, such as a schedule, may not say what the default branch is.
if [[ -z $default_branch ]]; then
  default_branch=$(gh api "$repo" --jq .default_branch)
fi
if [[ $GITHUB_REF_TYPE != branch || $GITHUB_REF_NAME != "$default_branch" ]]; then
  fail "releases are only published from the default branch ($default_branch), and this run is on $GITHUB_REF_NAME"
fi

# The release is tagged at the commit the run started from, so the files
# zipped must be that commit's: not another branch checked out by hand, and not
# a commit an earlier step made.
if [[ -n ${GITHUB_WORKSPACE:-} ]]; then
  head=$(git -C "$GITHUB_WORKSPACE" rev-parse HEAD 2>/dev/null || true)
  if [[ -n $head && $head != "$GITHUB_SHA" ]]; then
    fail "the files checked out are not the commit this run started from ($GITHUB_SHA), so they cannot be released as it; check out the default branch without a ref, and do not commit before this step"
  fi
fi

# Drafts are in this list too, since the token may write to the repository.
releases=$(gh api --paginate "$repo/releases?per_page=100" \
  --jq '.[] | [.id, .draft, .tag_name] | @tsv')
drafts=()
while IFS=$'\t' read -r id draft tag; do
  # The bare version covers releases made by hand before using this action.
  if [[ $draft == false && ($tag == "$TAG" || $tag == "$VERSION") ]]; then
    echo "::notice::version $VERSION is already released; change \"version\" in mod-manifest.json to publish again"
    echo "released=false" >>"$GITHUB_OUTPUT"
    exit 0
  fi
  if [[ $draft == true && $tag == "$TAG" ]]; then
    drafts+=("$id")
  fi
done <<<"$releases"

# The commit the tag points at, if there is such a tag. This lists every tag
# that starts with the name, so look for the exact one.
refs=$(gh api "$repo/git/matching-refs/tags/$TAG" \
  --jq '.[] | [.ref, .object.type, .object.sha] | @tsv')
type='' commit=''
while IFS=$'\t' read -r ref object_type sha; do
  if [[ $ref == "refs/tags/$TAG" ]]; then
    type=$object_type commit=$sha
  fi
done <<<"$refs"
# An annotated tag points at a tag object, which points at the commit.
while [[ $type == tag ]]; do
  object=$(gh api "$repo/git/tags/$commit" --jq '[.object.type, .object.sha] | @tsv')
  IFS=$'\t' read -r type commit <<<"$object"
done
if [[ -n $commit && $commit != "$GITHUB_SHA" ]]; then
  fail "tag $TAG already exists on another commit; delete the tag or change \"version\" in mod-manifest.json"
fi

# Left by a failed run. Deleting a release by its id leaves any tag in place.
for id in ${drafts[@]+"${drafts[@]}"}; do
  gh api -X DELETE "$repo/releases/$id"
done

create=(release create "$TAG" "$ASSET" --repo "$GITHUB_REPOSITORY"
  --title "$NAME" --generate-notes --target "$GITHUB_SHA")
if [[ -n $commit ]]; then
  create+=(--verify-tag)
fi
gh "${create[@]}"
echo "released=true" >>"$GITHUB_OUTPUT"
