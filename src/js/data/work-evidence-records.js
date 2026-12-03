// Expand the verified snapshot into the same GitHub records used by the live project feed.
export function repository(fields) {
  const { name, owner = { login: 'mangeshraut712' } } = fields;
  const fullName = fields.full_name ?? `${owner?.login}/${name}`;
  return {
    id: fields.id,
    name,
    full_name: fullName,
    description: null,
    html_url: `https://github.com/${fullName}`,
    homepage: null,
    language: null,
    topics: [],
    stargazers_count: 0,
    forks_count: 0,
    open_issues_count: 0,
    size: fields.size,
    license: null,
    default_branch: 'main',
    updated_at: fields.updated_at,
    pushed_at: fields.pushed_at,
    fork: false,
    archived: false,
    owner,
    ...fields,
  };
}

export function contribution(fields) {
  const { repository, number, title, mergedAt } = fields;
  return {
    repository,
    number,
    title,
    url: `https://github.com/${repository}/pull/${number}`,
    mergedAt,
    ...fields,
  };
}
